import unittest
from unittest.mock import patch

from clip_factory.infrastructure.concurrency import ConcurrencyLimit, ConcurrencyLimitReached


class ConcurrencyLimitTests(unittest.TestCase):
    def test_refuses_over_the_cap_and_frees_released_slots(self) -> None:
        limit = ConcurrencyLimit(2)
        first = limit.acquire()
        with limit.slot(), self.assertRaises(ConcurrencyLimitReached):
            limit.acquire()
        limit.release(first)
        limit.acquire()
        limit.acquire()

    def test_unreleased_slot_expires_after_its_lease(self) -> None:
        limit = ConcurrencyLimit(1, lease_seconds=10)
        with patch(
            "clip_factory.infrastructure.concurrency.monotonic", side_effect=[0.0, 5.0, 11.0]
        ):
            limit.acquire()
            with self.assertRaises(ConcurrencyLimitReached):
                limit.acquire()
            limit.acquire()


if __name__ == "__main__":
    unittest.main()
