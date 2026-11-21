import json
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
)
from clip_factory.features.jobs import InvocationBudgetExhausted, JobQueue, ModelAccountUnavailable
from clip_factory.infrastructure.database import Database

MODEL_STAGES = frozenset({"select", "assess"})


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
    claim_file = Path(sys.argv[1]).resolve()
    claim = json.loads(claim_file.read_text(encoding="utf-8"))
    settings = ServiceSettings.from_env()
    database = Database(settings.database_url)
    try:
        outcome = StageActions(JobQueue(database), settings, claim, claim_file.parent).execute()
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
        state = failure_state(error, claim["stage"], claim_file.parent)
        outcome = {
            "failure": {
                "state": state,
                "error": {
                    "kind": type(error).__name__,
                    "reason": state,
                    "ambiguous": error.ambiguous
                    if isinstance(error, EditorialFailure)
                    else isinstance(error, subprocess.TimeoutExpired)
                    and claim["stage"] in MODEL_STAGES,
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
