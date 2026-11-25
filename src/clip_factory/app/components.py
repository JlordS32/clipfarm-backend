from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field, fields
from types import MappingProxyType
from typing import Protocol

from clip_factory.features.credentials import SecretStore
from clip_factory.features.detection import (
    DEFAULT_DETECTOR_ID,
    DEFAULT_RANKER_ID,
    CandidateRanker,
    HeuristicDetector,
    MomentDetector,
    ScoreRanker,
)
from clip_factory.features.editorial import (
    API_FAMILIES,
    CLAUDE_PROVIDER,
    CLAUDE_RUNTIME,
    CODEX_PROVIDER,
    RUNTIME_POLICY_VERSION,
    AnthropicApiAgent,
    ApiUsageLedger,
    ClaudeAgent,
    CodexAgent,
    CredentialMode,
    EditorialAgent,
    OpenAiApiAgent,
    anthropic_api_key,
    api_credentials,
    api_model,
)
from clip_factory.features.processing import (
    FFMPEG_RENDERER_ID,
    FRAMING_ESTIMATOR_ID,
    LEGACY_FRAMING_ESTIMATOR_ID,
    PERSISTENT_EDGE_ESTIMATOR_ID,
    WHISPER_TRANSCRIBER_ID,
    ClipRenderer,
    FFmpegRenderer,
    FramingEstimator,
    HaarConsensusFramingEstimator,
    LegacyHaarConsensusFramingEstimator,
    Transcriber,
    WebcamBoxFramingEstimator,
    WhisperTranscriber,
)


class AgentFactory(Protocol):
    def __call__(
        self,
        model: str,
        max_calls: int,
        credential_mode: CredentialMode | None,
        /,
        *,
        secrets: SecretStore | None = None,
    ) -> EditorialAgent: ...


@dataclass(frozen=True)
class RuntimeEntry:
    """A registered editorial runtime: the provider it signs in through and its agent factory."""

    provider: str
    factory: AgentFactory


@dataclass(frozen=True)
class ComponentConfig:
    detector_id: str = DEFAULT_DETECTOR_ID
    ranker_id: str = DEFAULT_RANKER_ID
    transcriber_id: str = WHISPER_TRANSCRIBER_ID
    renderer_id: str = FFMPEG_RENDERER_ID
    framing_estimator_id: str = FRAMING_ESTIMATOR_ID
    editorial_runtime: str = RUNTIME_POLICY_VERSION

    def snapshot(self) -> dict[str, str]:
        return asdict(self)

    @classmethod
    def from_snapshot(cls, snapshot: Mapping[str, object]) -> "ComponentConfig":
        identifiers = {item.name: snapshot.get(item.name) for item in fields(cls)}
        if not all(isinstance(value, str) for value in identifiers.values()):
            raise TypeError("Pipeline snapshot requires every component identifier")
        return cls(**{name: str(value) for name, value in identifiers.items()})


def _codex_agent(
    model: str,
    max_calls: int,
    credential_mode: CredentialMode | None,
    /,
    *,
    secrets: SecretStore | None = None,
) -> EditorialAgent:
    return CodexAgent(model, max_calls=max_calls, credential_mode=credential_mode)


def _claude_agent(
    model: str,
    max_calls: int,
    credential_mode: CredentialMode | None,
    /,
    *,
    secrets: SecretStore | None = None,
) -> EditorialAgent:
    return ClaudeAgent(model, max_calls=max_calls, credential_mode=credential_mode)


def _api_agent(
    model: str,
    max_calls: int,
    credential_mode: CredentialMode | None,
    /,
    *,
    secrets: SecretStore | None = None,
) -> EditorialAgent:
    """An API editor with the owner's key and the monthly token guard, for any API family."""
    found = api_model(model)
    if found is None:
        raise ValueError("API editorial runtime requires an api: model")
    family = found[0]
    # Without a store (offline tools) the agent reports missing credentials instead of calling the API.
    if secrets is None:
        return (
            AnthropicApiAgent(model, lambda: None, max_calls=max_calls)
            if family.group == "anthropic"
            else OpenAiApiAgent(model, lambda: None, max_calls=max_calls)
        )
    ledger = ApiUsageLedger(secrets.db)
    if family.group == "anthropic":
        return AnthropicApiAgent(
            model,
            anthropic_api_key(secrets),
            max_calls=max_calls,
            guard=ledger.guard,
            record=ledger.record,
        )
    return OpenAiApiAgent(
        model,
        api_credentials(secrets, family.group),
        max_calls=max_calls,
        guard=ledger.guard,
        record=ledger.record,
    )


@dataclass(frozen=True)
class ComponentRegistry:
    detectors: Mapping[str, Callable[[], MomentDetector]]
    rankers: Mapping[str, Callable[[], CandidateRanker]]
    transcribers: Mapping[str, Callable[[], Transcriber]] = field(
        default_factory=lambda: MappingProxyType({WHISPER_TRANSCRIBER_ID: WhisperTranscriber})
    )
    renderers: Mapping[str, Callable[[], ClipRenderer]] = field(
        default_factory=lambda: MappingProxyType({FFMPEG_RENDERER_ID: FFmpegRenderer})
    )
    framing_estimators: Mapping[str, Callable[[], FramingEstimator]] = field(
        default_factory=lambda: MappingProxyType(
            {
                FRAMING_ESTIMATOR_ID: WebcamBoxFramingEstimator,
                PERSISTENT_EDGE_ESTIMATOR_ID: HaarConsensusFramingEstimator,
                # Jobs run with the estimator recorded in their snapshot, so earlier versions stay registered.
                LEGACY_FRAMING_ESTIMATOR_ID: LegacyHaarConsensusFramingEstimator,
            }
        )
    )
    agents: Mapping[str, RuntimeEntry] = field(
        default_factory=lambda: MappingProxyType(
            {
                RUNTIME_POLICY_VERSION: RuntimeEntry(CODEX_PROVIDER, _codex_agent),
                CLAUDE_RUNTIME: RuntimeEntry(CLAUDE_PROVIDER, _claude_agent),
                **{
                    family.runtime: RuntimeEntry(family.provider, _api_agent)
                    for family in API_FAMILIES.values()
                },
            }
        )
    )


@dataclass(frozen=True)
class ResolvedComponents:
    config: ComponentConfig
    detector: MomentDetector
    ranker: CandidateRanker
    transcriber: Transcriber
    framing_estimator: FramingEstimator
    renderer: ClipRenderer


DEFAULT_REGISTRY = ComponentRegistry(
    detectors=MappingProxyType({DEFAULT_DETECTOR_ID: HeuristicDetector}),
    rankers=MappingProxyType({DEFAULT_RANKER_ID: ScoreRanker}),
)


def _factory[Factory](factories: Mapping[str, Factory], component_id: str) -> Factory:
    if component_id not in factories:
        raise ValueError(f"Unsupported pipeline component: {component_id}")
    return factories[component_id]


def _registry(registry: ComponentRegistry | None) -> ComponentRegistry:
    return DEFAULT_REGISTRY if registry is None else registry


def validate_component_config(
    config: ComponentConfig, registry: ComponentRegistry | None = None
) -> None:
    selected = _registry(registry)
    _factory(selected.detectors, config.detector_id)
    _factory(selected.rankers, config.ranker_id)
    _factory(selected.transcribers, config.transcriber_id)
    _factory(selected.renderers, config.renderer_id)
    _factory(selected.framing_estimators, config.framing_estimator_id)
    _factory(selected.agents, config.editorial_runtime)


def resolve_components(
    config: ComponentConfig, registry: ComponentRegistry | None = None
) -> ResolvedComponents:
    selected = _registry(registry)
    validate_component_config(config, selected)
    return ResolvedComponents(
        config,
        selected.detectors[config.detector_id](),
        selected.rankers[config.ranker_id](),
        selected.transcribers[config.transcriber_id](),
        selected.framing_estimators[config.framing_estimator_id](),
        selected.renderers[config.renderer_id](),
    )


def create_renderer(
    config: ComponentConfig, registry: ComponentRegistry | None = None
) -> ClipRenderer:
    return _factory(_registry(registry).renderers, config.renderer_id)()


def create_agent(
    config: ComponentConfig,
    model: str,
    *,
    max_calls: int,
    credential_mode: CredentialMode | None = None,
    secrets: SecretStore | None = None,
    registry: ComponentRegistry | None = None,
) -> EditorialAgent:
    return _factory(_registry(registry).agents, config.editorial_runtime).factory(
        model, max_calls, credential_mode, secrets=secrets
    )


def provider_for_runtime(editorial_runtime: str, registry: ComponentRegistry | None = None) -> str:
    return _factory(_registry(registry).agents, editorial_runtime).provider


def registered_editorial_providers(registry: ComponentRegistry | None = None) -> list[str]:
    return sorted(editorial_runtimes_by_provider(registry))


def editorial_runtimes_by_provider(
    registry: ComponentRegistry | None = None,
) -> dict[str, list[str]]:
    runtimes: dict[str, list[str]] = {}
    for runtime, entry in _registry(registry).agents.items():
        runtimes.setdefault(entry.provider, []).append(runtime)
    return runtimes
