import unittest

from clip_factory.features.jobs import verdict_history
from clip_factory.features.jobs.queries import editorial_verdict

SKIP = {"disposition": "reject", "reason": "Routine driving.", "concerns": ["No payoff"]}
KEEP = {"disposition": "keep", "reason": "Clear reaction.", "concerns": []}


class VerdictHistoryTests(unittest.TestCase):
    def test_each_stage_result_adds_a_verdict_and_the_latest_wins(self) -> None:
        first = verdict_history({}, {"decision": SKIP})
        self.assertEqual(
            first,
            [
                {
                    "stage": "select",
                    "outcome": "reject",
                    "reason": "Routine driving.",
                    "concerns": ["No payoff"],
                }
            ],
        )
        retried = verdict_history({"verdicts": first, "decision": SKIP}, {"decision": KEEP})
        self.assertEqual([entry["outcome"] for entry in retried], ["reject", "keep"])
        self.assertEqual(editorial_verdict({"verdicts": retried})["reason"], "Clear reaction.")

    def test_assessment_keeps_the_decisions_concerns(self) -> None:
        context = {"decision": SKIP, "verdicts": verdict_history({}, {"decision": SKIP})}
        assessed = verdict_history(
            context, {"assessment": {"outcome": "accept", "reason": "Reads well."}}
        )
        self.assertEqual(
            assessed[-1],
            {
                "stage": "assess",
                "outcome": "accept",
                "reason": "Reads well.",
                "concerns": ["No payoff"],
            },
        )

    def test_a_retry_is_not_hidden_behind_an_old_assessment(self) -> None:
        stale = {
            "assessment": {"outcome": "reject", "reason": "Old preview."},
            "decision": KEEP,
            "verdicts": verdict_history({}, {"decision": KEEP}),
        }
        self.assertEqual(editorial_verdict(stale)["reason"], "Clear reaction.")


if __name__ == "__main__":
    unittest.main()
