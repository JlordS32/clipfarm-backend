import math
from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass, field

from clip_factory.limits import SOURCE_WINDOW_MAX_MS

from .signals import SIGNAL_STEP_MS, SignalFamily, SignalSeries

FUSION_PRODUCER = "reciprocal-rank-fusion-v1"
FUSION_MEANING = "rank agreement across this recording's signals; not a highlight probability"
# A new moment stays at least this far from a moment the owner kept, so the same event is not offered again.
KEPT_MOMENT_CLEARANCE_MS = 30_000


@dataclass(frozen=True)
class FusionPolicy:
    # Each signal nominates at most this many peaks, at least this far apart.
    peaks_per_signal: int = 15
    peak_separation_ms: int = 30_000
    # A peak must sit at or above this percentile of its own signal to nominate.
    nominating_percentile: float = 0.95
    # A signal adds to a candidate's score only when it is at least this high inside the window.
    supporting_percentile: float = 0.75
    # Families at or above this percentile inside one window count as agreeing.
    agreeing_percentile: float = 0.9
    # The peak sits late in the window so the setup leads into it.
    preroll_ms: int = 25_000
    postroll_ms: int = 12_000
    minimum_window_ms: int = 10_000
    reciprocal_rank_offset: int = 60
    agreement_bonus: float = 0.01
    reserved_per_signal: int = 2
    max_candidates: int = 20
    kept_clearance_ms: int = KEPT_MOMENT_CLEARANCE_MS

    def __post_init__(self) -> None:
        if not 0 < self.preroll_ms + self.postroll_ms <= SOURCE_WINDOW_MAX_MS:
            raise ValueError("Fused windows must fit one source window")
        if not 0 < self.minimum_window_ms <= self.preroll_ms + self.postroll_ms:
            raise ValueError("Invalid minimum fused window")
        if not 0 <= self.supporting_percentile <= self.nominating_percentile <= 1:
            raise ValueError("Invalid fusion percentiles")
        if min(self.peaks_per_signal, self.max_candidates, self.reciprocal_rank_offset) < 1:
            raise ValueError("Fusion counts must be positive")
        if self.reserved_per_signal < 0 or self.agreement_bonus < 0 or self.peak_separation_ms < 0:
            raise ValueError("Invalid fusion reserve, bonus or separation")


@dataclass(frozen=True)
class SignalContribution:
    family: SignalFamily
    producer: str
    peak_ms: int
    percentile: float
    rank: int
    score: float
    nominated: bool


@dataclass(eq=False)
class FusedCandidate:
    start_ms: int
    end_ms: int
    anchor_ms: int
    score: float = 0.0
    contributions: dict[str, SignalContribution] = field(default_factory=dict)
    nominated_by: list[str] = field(default_factory=list)
    agreeing_families: list[str] = field(default_factory=list)


def percentile_ranks(values: Sequence[float | None]) -> list[float | None]:
    """Each observed value's share of observed values strictly below it, so signals in different units compare and
    a long run of identical quiet values ranks low rather than inheriting the top of its tie. Unobserved steps
    stay None."""
    observed = sorted(value for value in values if value is not None)
    if not observed:
        return [None] * len(values)
    return [
        None if value is None else bisect_left(observed, value) / len(observed) for value in values
    ]


def _peaks(
    series: SignalSeries, percentiles: Sequence[float | None], policy: FusionPolicy
) -> list[int]:
    """Steps of the strongest local peaks, strongest first, kept apart by the separation. A peak needs both a
    high percentile within the recording and a raw value above zero and the signal's own floor."""
    separation = policy.peak_separation_ms // SIGNAL_STEP_MS
    ordered = sorted(
        (
            step
            for step, value in enumerate(percentiles)
            if value is not None
            and value >= policy.nominating_percentile
            and (raw := series.values[step]) is not None
            and raw > 0
            and raw >= series.minimum_peak
        ),
        key=lambda step: (-(percentiles[step] or 0.0), step),
    )
    chosen: list[int] = []
    for step in ordered:
        if all(abs(step - other) >= separation for other in chosen):
            chosen.append(step)
            if len(chosen) == policy.peaks_per_signal:
                break
    return chosen


def _window_peak(
    percentiles: Sequence[float | None], start_ms: int, end_ms: int
) -> tuple[float, int] | None:
    first, last = start_ms // SIGNAL_STEP_MS, math.ceil(end_ms / SIGNAL_STEP_MS)
    observed = [
        (value, step)
        for step, value in enumerate(percentiles[first:last], first)
        if value is not None
    ]
    if not observed:
        return None
    value, step = max(observed, key=lambda pair: (pair[0], -pair[1]))
    return value, step * SIGNAL_STEP_MS


def fuse_signals(
    series: Sequence[SignalSeries],
    duration_ms: int,
    policy: FusionPolicy | None = None,
    *,
    keep: Sequence[tuple[int, int]] = (),
) -> list[FusedCandidate]:
    """Merges every available signal into one bounded candidate pool, best first.

    Each signal nominates its own peaks as windows; overlapping nominations merge into one candidate. Every
    available signal then ranks every candidate by its strongest percentile inside the window, and the candidate
    scores reciprocal rank fusion over the signals that support it, plus a small bonus per extra agreeing signal
    family. Missing signals are left out rather than scored zero. Each signal keeps a reserved number of its own
    best nominations so a dominant signal cannot crowd out the rest. `keep` lists windows already picked by the
    owner: they are never dropped, and a peak within `kept_clearance_ms` of one joins it instead of starting a
    new candidate."""
    policy = policy or FusionPolicy()
    available = [item for item in series if item.available]
    percentiles = {item.name: percentile_ranks(item.values) for item in available}

    # Nominate: strongest peaks across all signals first, so a weaker overlapping peak joins a stronger window.
    candidates = [FusedCandidate(start, end, start) for start, end in keep]
    clearance = {id(candidate): policy.kept_clearance_ms for candidate in candidates}
    nominations = sorted(
        (
            (percentiles[item.name][step] or 0.0, step * SIGNAL_STEP_MS, item.name)
            for item in available
            for step in _peaks(item, percentiles[item.name], policy)
        ),
        key=lambda nomination: (-nomination[0], nomination[1], nomination[2]),
    )
    for _, at_ms, name in nominations:
        home = next(
            (
                candidate
                for candidate in candidates
                if candidate.start_ms - clearance.get(id(candidate), 0)
                <= at_ms
                < candidate.end_ms + clearance.get(id(candidate), 0)
            ),
            None,
        )
        if home is not None:
            if name not in home.nominated_by:
                home.nominated_by.append(name)
            continue
        start_ms, end_ms = (
            max(0, at_ms - policy.preroll_ms),
            min(duration_ms, at_ms + policy.postroll_ms),
        )
        # A peak beside an existing candidate gets the space up to it instead of overlapping it.
        for other in candidates:
            gap = clearance.get(id(other), 0)
            if other.end_ms <= at_ms:
                start_ms = max(start_ms, other.end_ms + gap)
            elif other.start_ms > at_ms:
                end_ms = min(end_ms, other.start_ms - gap)
        if end_ms - start_ms >= policy.minimum_window_ms:
            candidates.append(FusedCandidate(start_ms, end_ms, at_ms, nominated_by=[name]))

    # Score: each signal ranks every candidate it observed; supporting signals add reciprocal-rank credit.
    for item in available:
        peaks = {
            id(candidate): peak
            for candidate in candidates
            if (peak := _window_peak(percentiles[item.name], candidate.start_ms, candidate.end_ms))
            is not None
        }
        ordered = sorted(
            candidates, key=lambda candidate: -(peaks.get(id(candidate), (-1.0, 0))[0])
        )
        for rank, candidate in enumerate(ordered, 1):
            peak = peaks.get(id(candidate))
            if peak is None:
                continue
            percentile, peak_ms = peak
            supports = percentile >= policy.supporting_percentile
            score = 1 / (policy.reciprocal_rank_offset + rank) if supports else 0.0
            candidate.contributions[item.name] = SignalContribution(
                item.family,
                item.producer,
                peak_ms,
                round(percentile, 4),
                rank,
                score,
                item.name in candidate.nominated_by,
            )
            if (
                percentile >= policy.agreeing_percentile
                and item.family not in candidate.agreeing_families
            ):
                candidate.agreeing_families.append(item.family)
    for candidate in candidates:
        bonus = policy.agreement_bonus * max(0, len(candidate.agreeing_families) - 1)
        candidate.score = sum(item.score for item in candidate.contributions.values()) + bonus
        # The anchor follows the strongest nominating signal's peak inside the window.
        nominated = [
            candidate.contributions[name]
            for name in candidate.nominated_by
            if name in candidate.contributions
        ]
        if nominated:
            candidate.anchor_ms = max(nominated, key=lambda item: item.percentile).peak_ms

    # Fill the pool: owner picks, then each signal's reserved best nominations, then the best fused scores.
    ordered = sorted(candidates, key=lambda candidate: (-candidate.score, candidate.start_ms))
    kept = {(start, end) for start, end in keep}
    pool = [candidate for candidate in ordered if (candidate.start_ms, candidate.end_ms) in kept]
    for item in available:
        own = [
            candidate
            for candidate in ordered
            if item.name in candidate.nominated_by and candidate not in pool
        ]
        pool += own[: policy.reserved_per_signal]
    pool += [candidate for candidate in ordered if candidate not in pool]
    limit = max(policy.max_candidates, len(kept))
    return sorted(pool[:limit], key=lambda candidate: (-candidate.score, candidate.start_ms))
