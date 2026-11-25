import logging
import unittest

from pydantic import BaseModel, ValidationError

from clip_factory.infrastructure.logging import log_event, owner_reason, scrub_error, scrub_text


class OperationLogTests(unittest.TestCase):
    def test_strips_signed_urls_and_secrets(self) -> None:
        text = scrub_text("fetch https://cdn.example/a?sig=secret failed token=abc")
        self.assertIn("https://cdn.example/a", text)
        self.assertNotIn("sig=", text)
        self.assertNotIn("abc", text)
        self.assertIn("token=[redacted]", text)

    def test_owner_reason_keeps_a_sentence_and_hides_paths(self) -> None:
        self.assertEqual(
            owner_reason(ValueError("Scan is already running"), "fallback"),
            "Scan is already running.",
        )
        self.assertEqual(owner_reason(ValueError(r"C:\clips\source.mp4"), "fallback"), "fallback")
        self.assertEqual(owner_reason(ValueError(""), "fallback"), "fallback")

    def test_validation_errors_stay_generic(self) -> None:
        class Sample(BaseModel):
            name: str

        with self.assertRaises(ValidationError) as caught:
            Sample()
        error = caught.exception
        self.assertEqual(scrub_error(error), "1 validation error(s)")
        self.assertEqual(owner_reason(error, "Invalid request"), "Invalid request")

    def test_event_line_starts_with_the_name_and_scrubs_the_reason(self) -> None:
        class Capture(logging.Handler):
            def __init__(self) -> None:
                super().__init__()
                self.lines: list[str] = []

            def emit(self, record: logging.LogRecord) -> None:
                self.lines.append(record.getMessage())

        capture = Capture()
        log = logging.getLogger("clipfarm.test.events")
        log.addHandler(capture)
        log.setLevel(logging.INFO)
        log.propagate = False
        try:
            log_event(
                log,
                logging.WARNING,
                "scan.chunk.unavailable",
                scan="abc",
                reason=ValueError("token=abc https://cdn.example/a?sig=1"),
            )
        finally:
            log.removeHandler(capture)
        line = capture.lines[0]
        self.assertTrue(line.startswith("scan.chunk.unavailable"))
        self.assertIn("scan=abc", line)
        self.assertNotIn("sig=", line)
        self.assertIn("token=[redacted]", line)
