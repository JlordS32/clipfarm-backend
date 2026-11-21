import unittest

from clip_factory.features.detection import LiveSignalPolicy, LiveSignalState, RollingMomentDetector


class LiveDetectionTests(unittest.TestCase):
    def test_relative_audio_warmup_duplicates_and_restart(self) -> None:
        detector = RollingMomentDetector()
        state = LiveSignalState()
        self.assertEqual(detector.consume_audio(state, 0, 0, [-40.0] * 10), [])
        restored = LiveSignalState.model_validate_json(state.model_dump_json())
        proposals = detector.consume_audio(restored, 0, 10000, [-20.0, -40.0])
        self.assertEqual(len(proposals), 1)
        self.assertEqual((proposals[0].start_ms, proposals[0].end_ms), (0, 35000))
        self.assertEqual(proposals[0].strength, 20)
        self.assertEqual(detector.consume_audio(restored, 0, 10000, [-20.0, -40.0]), [])

    def test_loudness_alone_and_quiet_audio_are_not_proposals(self) -> None:
        detector = RollingMomentDetector()
        self.assertEqual(detector.consume_audio(LiveSignalState(), 0, 0, [-10.0] * 100), [])
        state = LiveSignalState()
        self.assertEqual(detector.consume_audio(state, 0, 0, [-80.0] * 10 + [-50.0]), [])

    def test_reconnect_and_gap_reset_baseline_and_bounded_state(self) -> None:
        detector = RollingMomentDetector()
        state = LiveSignalState()
        detector.consume_audio(state, 0, 0, [-40.0] * 10)
        self.assertEqual(detector.consume_audio(state, 1, 10000, [-10.0]), [])
        self.assertEqual(state.audio_baseline, [-10.0])
        self.assertEqual(detector.consume_audio(state, 1, 30000, [-10.0]), [])
        for index in range(5):
            detector.consume_audio(state, 1, 31000 + index * 100000, [-40.0] * 100)
        self.assertLessEqual(len(state.audio_baseline), 300)

    def test_chat_requires_absolute_and_relative_burst(self) -> None:
        detector = RollingMomentDetector()
        self.assertIsNone(detector.propose_chat(20000, 3, 0))
        self.assertIsNone(detector.propose_chat(20000, 20, 2))
        proposal = detector.propose_chat(20000, 30, 1)
        assert proposal is not None
        self.assertEqual(proposal.kind, "chat")
        self.assertEqual(proposal.strength, 3)

    def test_invalid_signals_and_policy_are_rejected(self) -> None:
        detector = RollingMomentDetector()
        for value in [float("nan"), float("inf"), -300.0]:
            with self.assertRaises(ValueError):
                detector.consume_audio(LiveSignalState(), 0, 0, [value])
        with self.assertRaises(ValueError):
            LiveSignalPolicy(preroll_ms=120000, postroll_ms=1000)
        with self.assertRaises(ValueError):
            detector.propose_chat(0, 5, float("nan"))
