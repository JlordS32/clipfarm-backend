import json
import subprocess
import sys
from pathlib import Path

from clip_factory.features.editorial import EditorialFailure
from clip_factory.features.jobs import JobQueue
from clip_factory.infrastructure.database import Database

from .settings import ServiceSettings
from .stages import StageActions


def main() -> None:
    claim_file = Path(sys.argv[1]).resolve()
    claim = json.loads(claim_file.read_text(encoding="utf-8"))
    settings = ServiceSettings.from_env()
    database = Database(settings.database_url)
    try:
        outcome = StageActions(JobQueue(database), settings, claim, claim_file.parent).execute()
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
        state: str = error.state if isinstance(error, EditorialFailure) else "retry"
        message = str(error)
        if isinstance(error, ValueError):
            state = "failed" if claim["stage"] not in {"select", "assess"} else "retry"
        if any(
            word in message.lower()
            for word in ["budget", "disabled", "blocked", "model is not supported"]
        ):
            state = "blocked"
        if "auth_required" in message:
            state = "auth_required"
        for events in claim_file.parent.glob("events-*.jsonl"):
            for line in events.read_text(encoding="utf-8").splitlines():
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if event.get("type") in {"error", "turn.failed"}:
                    text = json.dumps(event).lower()
                    if "usage_limit_reached" in text or "quota_exceeded" in text:
                        state = "waiting_quota"
                    elif "unauthorized" in text or "authentication_error" in text:
                        state = "auth_required"
                    elif "model_not_found" in text:
                        state = "blocked"
        outcome = {
            "failure": {
                "state": state,
                "error": {
                    "kind": type(error).__name__,
                    "reason": state,
                    "ambiguous": error.ambiguous
                    if isinstance(error, EditorialFailure)
                    else isinstance(error, subprocess.TimeoutExpired)
                    and claim["stage"] in {"select", "assess"},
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
