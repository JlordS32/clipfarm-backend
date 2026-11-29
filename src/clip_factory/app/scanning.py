from collections.abc import Callable

from clip_factory.app.components import provider_for_runtime
from clip_factory.app.recording_names import name_finished_recording
from clip_factory.app.settings import ServiceSettings
from clip_factory.features.jobs import JobQueue
from clip_factory.features.scans import RecordingScanner, ScanService, ScanStore
from clip_factory.infrastructure.database import Database


def build_scan_service(
    database: Database,
    settings: ServiceSettings,
    current: Callable[[], ServiceSettings] | None = None,
) -> ScanService:
    return ScanService(
        ScanStore(database),
        JobQueue(database, settings.queue_policy(), runtime_provider=provider_for_runtime),
        max_candidates=lambda: (current() if current else settings).manual_max_clips,
        detector_id=settings.detector_id,
        ranker_id=settings.ranker_id,
        editorial_runtime=lambda: (current() if current else settings).editorial_runtime,
        default_model=lambda: (current() if current else settings).default_model,
        source_quality=lambda: (current() if current else settings).source_quality,
    )


def scan_once(
    database: Database,
    settings: ServiceSettings,
    worker_id: str,
    scanner: RecordingScanner | None = None,
) -> bool:
    service = build_scan_service(database, settings)
    # Picks that waited for queue capacity are admitted before any new scan work.
    service.admit_waiting()
    scanner = scanner or RecordingScanner(service.store, settings.work_root / "scans")
    scan = service.store.claim(worker_id, settings.max_running_scans, scanner.policy.lease_seconds)
    if scan is None:
        return False
    scanner.run(scan)
    # Named after the scan, so the moments it found can inform the name.
    name_finished_recording(database, settings, scan["id"])
    return True
