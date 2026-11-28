import logging
import shutil
from typing import Any

from clip_factory.app.components import ComponentConfig, create_agent
from clip_factory.app.operational import default_editor, effective_settings
from clip_factory.app.settings import ServiceSettings
from clip_factory.features.credentials import SecretStore
from clip_factory.features.editorial import (
    EditorialBudgetExhausted,
    EditorialFailure,
    EvidencePacket,
    RecordingName,
)
from clip_factory.features.jobs import JobQueue
from clip_factory.features.scans import ScanStore
from clip_factory.infrastructure.database import Database
from clip_factory.infrastructure.logging import log_event
from clip_factory.limits import NO_EDITOR_MODEL

from .components import provider_for_runtime

logger = logging.getLogger(__name__)
NAMED_STATES = frozenset({"ready", "partial"})
# The moments the editor reads to name a recording; the strongest few say what happened.
NAMING_MOMENTS = 12


def recording_packet(scan: dict[str, Any]) -> EvidencePacket:
    """What the editor may read to name a recording: its title, streamer, length and strongest moments. No frames,
    transcript or media, so naming stays one small call."""
    candidates = sorted(
        scan["candidates"],
        key=lambda candidate: candidate["strength"],
        reverse=True,
    )[:NAMING_MOMENTS]
    return EvidencePacket(
        packet_id=f"recording-name-{scan['id']}",
        duration_ms=int(scan["duration_ms"] or 1),
        source_credit={"title": scan["name"] or "", "creator": scan["creator"] or ""},
        transcript=[],
        frames=[],
        candidates=[
            {
                "start_ms": candidate["start_ms"],
                "end_ms": candidate["end_ms"],
                "summary": (candidate.get("evidence") or {}).get("summary"),
                "chat_words": (candidate.get("evidence") or {}).get("chat_words"),
            }
            for candidate in candidates
        ],
    )


def clean_name(result: RecordingName) -> str | None:
    """One readable line; quotes the model wrapped around it are dropped."""
    line = " ".join(result.name.split()).strip("\"'“”‘’ ")
    return line or None


def name_finished_recording(database: Database, settings: ServiceSettings, scan_id: str) -> None:
    """Ask the editor chosen in Settings to name a recording that just finished scanning. It runs only when the AI
    editor and naming are on, the recording still has an automatic name, and that editor is ready and idle, so it
    never waits behind or delays clip work. A failure leaves the stream's own title in place."""
    current = effective_settings(database, settings)
    if not (current.editorial_enabled and current.editorial_naming):
        return
    store = ScanStore(database)
    scan = store.get(scan_id)
    if (
        scan is None
        or scan["state"] not in NAMED_STATES
        or scan["name_origin"] not in (None, "stream")
        or not scan["candidates"]
        # A recording scanned with no AI editor is never sent to one, not even for its name.
        or scan["model"] == NO_EDITOR_MODEL
    ):
        return
    model, runtime, provider = default_editor(current)
    queue = JobQueue(database, settings.queue_policy(), runtime_provider=provider_for_runtime)
    account = queue.account_status(provider)
    if account["state"] != "ready" or account["active_invocations"]:
        return
    directory = settings.work_root / "names" / scan_id
    try:
        agent = create_agent(
            ComponentConfig(editorial_runtime=runtime),
            model,
            max_calls=1,
            credential_mode=account.get("credential_mode"),
            secrets=SecretStore(database),
        )
        name = clean_name(agent.name_recording(recording_packet(scan), str(directory)))
    except EditorialFailure as error:
        # A spent plan or an expired sign-in also stops clip work, so the owner sees it in the same banner.
        if not error.ambiguous and error.state in {"waiting_quota", "auth_required"}:
            queue.set_account_state(error.state, error.state, provider=provider)
        log_event(logger, logging.INFO, "scan.name.skipped", scan=scan_id, reason=error)
        return
    except (EditorialBudgetExhausted, RuntimeError, OSError, ValueError) as error:
        log_event(logger, logging.INFO, "scan.name.skipped", scan=scan_id, reason=error)
        return
    finally:
        shutil.rmtree(directory, ignore_errors=True)
    if name and store.name_by_editor(scan_id, name):
        log_event(logger, logging.INFO, "scan.named", scan=scan_id, provider=provider)
