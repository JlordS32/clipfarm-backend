from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from types import MappingProxyType

from clip_factory.features.detection import (
    DEFAULT_DETECTOR_ID,
    DEFAULT_RANKER_ID,
    CandidateRanker,
    HeuristicDetector,
    MomentDetector,
    ScoreRanker,
)


@dataclass(frozen=True)
class ComponentConfig:
    detector_id: str = DEFAULT_DETECTOR_ID
    ranker_id: str = DEFAULT_RANKER_ID

    def snapshot(self) -> dict[str, str]:
        return asdict(self)

    @classmethod
    def from_snapshot(cls, snapshot: Mapping[str, object]) -> "ComponentConfig":
        detector_id = snapshot.get("detector_id")
        ranker_id = snapshot.get("ranker_id")
        if not isinstance(detector_id, str) or not isinstance(ranker_id, str):
            raise TypeError("Pipeline snapshot requires detector and ranker identifiers")
        return cls(detector_id=detector_id, ranker_id=ranker_id)


@dataclass(frozen=True)
class ComponentRegistry:
    detectors: Mapping[str, Callable[[], MomentDetector]]
    rankers: Mapping[str, Callable[[], CandidateRanker]]


@dataclass(frozen=True)
class ResolvedComponents:
    config: ComponentConfig
    detector: MomentDetector
    ranker: CandidateRanker


DEFAULT_REGISTRY = ComponentRegistry(
    detectors=MappingProxyType({DEFAULT_DETECTOR_ID: HeuristicDetector}),
    rankers=MappingProxyType({DEFAULT_RANKER_ID: ScoreRanker}),
)


def validate_component_config(
    config: ComponentConfig, registry: ComponentRegistry | None = None
) -> None:
    selected = DEFAULT_REGISTRY if registry is None else registry
    if config.detector_id not in selected.detectors:
        raise ValueError(f"Unsupported pipeline component: {config.detector_id}")
    if config.ranker_id not in selected.rankers:
        raise ValueError(f"Unsupported pipeline component: {config.ranker_id}")


def resolve_components(
    config: ComponentConfig, registry: ComponentRegistry | None = None
) -> ResolvedComponents:
    selected = DEFAULT_REGISTRY if registry is None else registry
    validate_component_config(config, selected)
    detector_factory = selected.detectors[config.detector_id]
    ranker_factory = selected.rankers[config.ranker_id]
    return ResolvedComponents(config, detector_factory(), ranker_factory())
