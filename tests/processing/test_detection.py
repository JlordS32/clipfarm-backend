import unittest

from clip_factory.features.detection import Candidate, HeuristicDetector, ScoreRanker
from clip_factory.features.processing import Transcript, Word


class DetectionTests(unittest.TestCase):
    def test_stable_intervals_and_no_overlap(self) -> None:
        transcript = Transcript(
            source_digest="digest",
            producer="fixture",
            words=[Word(text="what?", start_ms=12000, end_ms=12500)],
        )
        energy = [-40.0] * 90
        energy[45] = -5.0
        detector = HeuristicDetector()
        first = detector.detect(transcript, energy, 90000)
        self.assertEqual(first, detector.detect(transcript, energy, 90000))
        for candidate in first:
            self.assertGreaterEqual(candidate.start_ms, 0)
            self.assertLessEqual(candidate.end_ms, 90000)
            self.assertLessEqual(candidate.end_ms - candidate.start_ms, 25000)
        for a, b in zip(
            sorted(first, key=lambda c: c.start_ms), sorted(first, key=lambda c: c.start_ms)[1:]
        ):
            self.assertLessEqual(a.end_ms, b.start_ms)

    def test_ranker_rejects_unrelated_score_semantics(self) -> None:
        candidate = Candidate(
            candidate_id="x", start_ms=0, end_ms=1000, score=0.9, producer="unknown-model"
        )
        with self.assertRaises(ValueError):
            ScoreRanker().rank([candidate])
