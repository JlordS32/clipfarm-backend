import unittest
from types import MappingProxyType
from unittest.mock import Mock

from clip_factory.app.components import (
    DEFAULT_REGISTRY,
    ComponentConfig,
    ComponentRegistry,
    RuntimeEntry,
    create_agent,
    provider_for_runtime,
    validate_component_config,
)
from clip_factory.features.editorial import CODEX_PROVIDER, RUNTIME_POLICY_VERSION
from clip_factory.features.imports import pipeline_snapshot, submit_video_link
from clip_factory.features.imports.video_link import VideoLinkImport

FIXTURE_RUNTIME = "fixture-tool-free-v1"
FIXTURE_PROVIDER = "fixture"


class FixtureAgent:
    calls = 0

    def __init__(
        self,
        model: str,
        max_calls: int,
        credential_mode: str | None = None,
        *,
        secrets: object = None,
    ) -> None:
        self.model = model
        self.max_calls = max_calls


def registry_with_fixture_runtime() -> ComponentRegistry:
    return ComponentRegistry(
        detectors=DEFAULT_REGISTRY.detectors,
        rankers=DEFAULT_REGISTRY.rankers,
        agents=MappingProxyType(
            {
                **DEFAULT_REGISTRY.agents,
                FIXTURE_RUNTIME: RuntimeEntry(FIXTURE_PROVIDER, FixtureAgent),
            }
        ),
    )


class RuntimeSelectionTests(unittest.TestCase):
    def test_the_default_runtime_resolves_to_the_codex_provider(self) -> None:
        self.assertEqual(provider_for_runtime(RUNTIME_POLICY_VERSION), CODEX_PROVIDER)
        self.assertEqual(ComponentConfig().editorial_runtime, RUNTIME_POLICY_VERSION)

    def test_a_registered_runtime_names_its_provider_and_builds_its_agent(self) -> None:
        registry = registry_with_fixture_runtime()
        self.assertEqual(provider_for_runtime(FIXTURE_RUNTIME, registry), FIXTURE_PROVIDER)
        config = ComponentConfig(editorial_runtime=FIXTURE_RUNTIME)
        validate_component_config(config, registry)
        agent = create_agent(config, "configured-model", max_calls=2, registry=registry)
        self.assertIsInstance(agent, FixtureAgent)

    def test_an_unregistered_runtime_fails_closed(self) -> None:
        with self.assertRaises(ValueError):
            validate_component_config(ComponentConfig(editorial_runtime="absent-runtime-v9"))
        with self.assertRaises(ValueError):
            provider_for_runtime("absent-runtime-v9")

    def test_submission_records_the_selected_runtime_in_the_snapshot(self) -> None:
        self.assertEqual(
            pipeline_snapshot("configured-model")["editorial_runtime"], RUNTIME_POLICY_VERSION
        )
        self.assertEqual(
            pipeline_snapshot("configured-model", editorial_runtime=FIXTURE_RUNTIME)[
                "editorial_runtime"
            ],
            FIXTURE_RUNTIME,
        )

    def test_video_link_submission_threads_the_selected_runtime(self) -> None:
        queue = Mock()
        queue.submit.side_effect = lambda *args, **kwargs: {"snapshot": args[2]}
        request = VideoLinkImport(url="https://youtu.be/iatsOnNoLiI", model="configured-model")
        submitted = submit_video_link(
            queue,
            request,
            "runtime-key",
            detector_id=ComponentConfig().detector_id,
            ranker_id=ComponentConfig().ranker_id,
            editorial_runtime=FIXTURE_RUNTIME,
        )
        self.assertEqual(submitted["snapshot"]["editorial_runtime"], FIXTURE_RUNTIME)


if __name__ == "__main__":
    unittest.main()
