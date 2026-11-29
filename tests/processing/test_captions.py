import unittest

from clip_factory.features.processing.captions import build_captions
from clip_factory.features.processing.evidence import Word


def words(*items: tuple[str, int, int]) -> list[Word]:
    return [Word(text=text, start_ms=start, end_ms=end) for text, start, end in items]


class CaptionTests(unittest.TestCase):
    def test_groups_three_words_and_highlights_the_spoken_one(self) -> None:
        script = build_captions(
            words(("like", 0, 200), ("find", 200, 400), ("a", 400, 500), ("ride", 500, 900)),
            0,
            2000,
            "",
            "fill",
        )
        spoken = [line for line in script.splitlines() if ",Spoken," in line]
        self.assertEqual(len(spoken), 4)
        self.assertIn(r"{\c&H0000E5FF&}LIKE{\c&H00FFFFFF&} FIND A", spoken[0])
        self.assertIn(r"\fscx112", spoken[0])
        self.assertTrue(spoken[3].endswith(r"{\c&H0000E5FF&}RIDE{\c&H00FFFFFF&}"))

    def test_breaks_groups_at_pauses_and_sentence_ends(self) -> None:
        script = build_captions(
            words(("wait.", 0, 300), ("go", 400, 600), ("now", 2000, 2300)), 0, 3000, "", "blur"
        )
        spoken = [line for line in script.splitlines() if ",Spoken," in line]
        self.assertEqual(len(spoken), 3)
        self.assertNotIn("GO", spoken[0])
        self.assertNotIn("NOW", spoken[1])
        self.assertIn("pos(540,1480)", spoken[0])

    def test_stack_title_sits_in_the_band_and_escapes_override_braces(self) -> None:
        script = build_captions([], 0, 1000, "This job needs a {special} ride", "stack")
        band = next(line for line in script.splitlines() if ",Band," in line)
        self.assertIn(r"\pos(540,790)", band)
        self.assertIn("(special)", band)
        self.assertIn(r"\N", band)

    def test_words_outside_the_window_are_left_out(self) -> None:
        script = build_captions(
            words(("before", 0, 100), ("inside", 1100, 1300)), 1000, 2000, "", "react"
        )
        self.assertNotIn("BEFORE", script)
        self.assertIn("0:00:00.10", script)


if __name__ == "__main__":
    unittest.main()
