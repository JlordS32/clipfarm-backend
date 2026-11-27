import json
import logging
import subprocess
import sys
from pathlib import Path

from clip_factory.app.pipeline.stages import StageActions
from clip_factory.app.settings import ServiceSettings
from clip_factory.features.editorial import (
    EditorialBudgetExhausted,
    EditorialDisabled,
    EditorialFailure,
    reported_failure,
    reported_reset,
)
from clip_factory.features.jobs import InvocationBudgetExhausted, JobQueue, ModelAccountUnavailable
from clip_factory.infrastructure.database import Database
from clip_factory.infrastructure.logging import configure_logging, log_event, scrub_error

MODEL_STAGES = frozenset({"select", "assess"})
logger = logging.getLogger(__name__)


def failure_state(error: Exception, stage: str, workspace: Path) -> str:
    blocking_errors = (
        EditorialDisabled,
        EditorialBudgetExhausted,
        InvocationBudgetExhausted,
        ModelAccountUnavailable,
    )
    state = "retry"
    if isinstance(error, EditorialFailure):
        state = error.state
    elif isinstance(error, blocking_errors):
        state = "blocked"
    elif isinstance(error, ValueError) and stage not in MODEL_STAGES:
        state = "failed"

    # Provider-reported quota, auth and model errors outrank the local classification.
    for events in workspace.glob("events-*.jsonl"):
        state = reported_failure(events) or state
    return state


def main() -> None:
    configure_logging()
    claim_file = Path(sys.argv[1]).resolve()
    claim = json.loads(claim_file.read_text(encoding="utf-8"))
    settings = ServiceSettings.from_env()
    database = Database(settings.database_url)
    try:
        outcome = StageActions(JobQueue(database), settings, claim, claim_file.parent).execute()
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
        state = failure_state(error, claim["stage"], claim_file.parent)
        resets = [
            reset
            for events in claim_file.parent.glob("events-*.jsonl")
            if (reset := reported_reset(events))
        ]
        message = scrub_error(error)
        if error.__cause__ is not None:
            message = f"{message}: {scrub_error(error.__cause__)}"
        log_event(
            logger,
            logging.WARNING,
            "job.stage.failed",
            job=claim.get("id"),
            stage=claim["stage"],
            state=state,
            reason=message,
        )
        outcome = {
            "failure": {
                "state": state,
                "error": {
                    "kind": type(error).__name__,
                    "reason": state,
                    "message": message,
                    "ambiguous": error.ambiguous
                    if isinstance(error, EditorialFailure)
                    else isinstance(error, subprocess.TimeoutExpired)
                    and claim["stage"] in MODEL_STAGES,
                    "reset_at": max(resets).isoformat() if resets else None,
                },
            }
        }
    finally:
        database.close()
    path = claim_file.parent / "outcome.json"
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(outcome, default=str), encoding="utf-8")
    temporary.replace(path)


if __name__ == "__main__":
    main()
