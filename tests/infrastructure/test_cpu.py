import os
import sys
import unittest
from unittest.mock import patch

from clip_factory.infrastructure.cpu import (
    MEDIA_THREADS_ENV,
    background_priority,
    media_threads,
    thread_limits,
)


class MediaThreadTests(unittest.TestCase):
    def test_encoders_take_half_the_processors_unless_configured(self) -> None:
        with (
            patch.dict(os.environ, {MEDIA_THREADS_ENV: ""}),
            patch("os.cpu_count", return_value=20),
        ):
            self.assertEqual(media_threads(), 10)
        with patch.dict(os.environ, {MEDIA_THREADS_ENV: ""}), patch("os.cpu_count", return_value=2):
            self.assertEqual(media_threads(), 2)
        with patch.dict(os.environ, {MEDIA_THREADS_ENV: "4"}):
            self.assertEqual(media_threads(), 4)

    def test_numeric_libraries_share_the_budget_unless_already_set(self) -> None:
        with patch.dict(os.environ, {MEDIA_THREADS_ENV: "6"}):
            limits = thread_limits({"OMP_NUM_THREADS": "2", "PATH": "x"})
        self.assertEqual(limits["OMP_NUM_THREADS"], "2")
        self.assertEqual(limits["OPENBLAS_NUM_THREADS"], "6")
        self.assertEqual(limits["PATH"], "x")

    def test_a_bad_setting_is_refused(self) -> None:
        for value in ("0", "65", "many"):
            with patch.dict(os.environ, {MEDIA_THREADS_ENV: value}), self.assertRaises(ValueError):
                media_threads()

    @unittest.skipUnless(sys.platform == "win32", "Windows priority classes")
    def test_background_work_starts_below_normal_priority(self) -> None:
        import subprocess

        self.assertEqual(
            background_priority(), {"creationflags": subprocess.BELOW_NORMAL_PRIORITY_CLASS}
        )


if __name__ == "__main__":
    unittest.main()
