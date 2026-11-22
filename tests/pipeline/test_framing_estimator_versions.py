import unittest

from clip_factory.app.components import ComponentConfig, resolve_components
from clip_factory.features.processing import (
    FRAMING_ESTIMATOR_ID,
    LEGACY_FRAMING_ESTIMATOR_ID,
    HaarConsensusFramingEstimator,
    LegacyHaarConsensusFramingEstimator,
)


class FramingEstimatorVersionTests(unittest.TestCase):
    def test_jobs_run_with_the_estimator_recorded_in_their_snapshot(self) -> None:
        # A job submitted before an estimator upgrade keeps its recorded component instead of failing to resolve.
        legacy = resolve_components(
            ComponentConfig(framing_estimator_id=LEGACY_FRAMING_ESTIMATOR_ID)
        )
        current = resolve_components(ComponentConfig())
        self.assertIsInstance(legacy.framing_estimator, LegacyHaarConsensusFramingEstimator)
        self.assertIsInstance(current.framing_estimator, HaarConsensusFramingEstimator)
        self.assertEqual(ComponentConfig().framing_estimator_id, FRAMING_ESTIMATOR_ID)

    def test_legacy_plans_record_the_legacy_producer(self) -> None:
        plan = LegacyHaarConsensusFramingEstimator().estimate([], "a" * 64, 1920, 1080)
        self.assertEqual(plan.producer, LEGACY_FRAMING_ESTIMATOR_ID)
        self.assertFalse(plan.supported)


if __name__ == "__main__":
    unittest.main()
