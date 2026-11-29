import logging
from collections.abc import Callable
from time import monotonic
from typing import Any

from clip_factory.features.editorial import editorial_runtime_for_model
from clip_factory.features.imports import VideoLinkImport, submit_video_link
from clip_factory.features.jobs import JobQueue, QueueCapacityReached
from clip_factory.features.processing import ClipLayoutPreference, NormalizedRectangle
from clip_factory.features.providers import (
    DEFAULT_SOURCE_QUALITY,
    SourceQuality,
    resolve_recording,
)
from clip_factory.features.providers.page_image import page_image, public_image
from clip_factory.infrastructure.logging import log_event

from .contracts import DEFAULT_PAGE_SIZE, ScanPolicy, ScanRequest
from .listing import RecordingLibraryFilters
from .store import ScanStore

Row = dict[str, Any]
DEFAULT_ADMISSION_BATCH = 20
logger = logging.getLogger(__name__)


class ScanService:
    def __init__(
        self,
        store: ScanStore,
        queue: JobQueue,
        *,
        max_candidates: Callable[[], int],
        detector_id: str,
        ranker_id: str,
        editorial_runtime: Callable[[], str],
        default_model: Callable[[], str] | None = None,
        source_quality: Callable[[], SourceQuality] = lambda: DEFAULT_SOURCE_QUALITY,
        policy: ScanPolicy | None = None,
    ) -> None:
        self.store = store
        self.queue = queue
        self.max_candidates = max_candidates
        self.detector_id = detector_id
        self.ranker_id = ranker_id
        self.editorial_runtime = editorial_runtime
        self.default_model = default_model
        self.source_quality = source_quality
        self.policy = policy or ScanPolicy()
        # Recordings whose page had no still, and when to ask the page again.
        self._poster_retry_at: dict[str, float] = {}

    def create(self, request: ScanRequest, key: str) -> Row:
        if not key.strip():
            raise ValueError("An idempotency key is required")
        editorial_runtime_for_model(request.model, self.editorial_runtime())
        if request.quality is None:
            request = request.model_copy(update={"quality": self.source_quality()})
        return self.store.create(request, key, self.max_candidates(), self.policy.descriptor())

    def poster(self, scan_id: str) -> str:
        found = self.store.poster(scan_id)
        if found is None:
            raise LookupError("Scan not found")
        page, stored = found
        # A stored generic still (Twitch's logo, kept before it was recognised) counts as missing.
        if stored and public_image(stored):
            return stored
        # A miss may be a passing network failure, so the page is asked again later rather than never; meanwhile
        # recording cards do not each wait on the page.
        retry_seconds = 600
        if monotonic() < self._poster_retry_at.get(scan_id, 0.0):
            raise LookupError("Thumbnail not available")
        thumbnail = page_image(page) or self._recording_still(page)
        if not thumbnail:
            self._poster_retry_at[scan_id] = monotonic() + retry_seconds
            raise LookupError("Thumbnail not available")
        self._poster_retry_at.pop(scan_id, None)
        self.store.remember_thumbnail(scan_id, thumbnail, replacing=stored)
        return thumbnail

    @staticmethod
    def _recording_still(page: str) -> str | None:
        # Twitch VOD pages render in the browser, so their own image is only the site logo; the VOD's metadata
        # names its real still.
        try:
            return resolve_recording(page).thumbnail
        except (ValueError, OSError, RuntimeError) as error:
            log_event(logger, logging.INFO, "scan.poster.metadata_unavailable", reason=error)
            return None

    def list_scans(
        self,
        limit: int = DEFAULT_PAGE_SIZE,
        before: str | None = None,
        profile_id: str | None = None,
        before_id: str | None = None,
    ) -> list[Row]:
        return self.store.list_scans(
            limit=limit, before=before, profile_id=profile_id, before_id=before_id
        )

    def list_recording_library(self, filters: RecordingLibraryFilters) -> list[Row]:
        return self.store.list_recording_library(filters)

    def cancel(self, scan_id: str) -> Row:
        return self.store.cancel(scan_id)

    def rescan(self, scan_id: str, mode: str, *, model: str | None = None) -> Row:
        if model is not None:
            editorial_runtime_for_model(model, self.editorial_runtime())
        return self.store.rescan(
            scan_id,
            mode,
            self.max_candidates(),
            self.policy.descriptor(),
            model=model,
        )

    def rename(self, scan_id: str, name: str | None) -> Row:
        return self.store.rename(scan_id, name)

    def set_webcam_box(self, scan_id: str, box: NormalizedRectangle | None) -> Row:
        return self.store.set_webcam_box(scan_id, box)

    def set_clip_layout(self, scan_id: str, layout: ClipLayoutPreference | None) -> Row:
        return self.store.set_clip_layout(scan_id, layout)

    def get(self, scan_id: str) -> Row | None:
        scan = self.store.get(scan_id)
        if scan is None:
            return None
        run_ids = [row["run_id"] for row in scan["candidates"] if row["run_id"]]
        runs = {run["id"]: run for run in self.queue.run_summaries(run_ids)} if run_ids else {}
        for candidate in scan["candidates"]:
            candidate["run"] = runs.get(candidate["run_id"])
        return scan

    def pick(self, scan_id: str, candidate_ids: list[int]) -> list[Row]:
        requested = list(dict.fromkeys(candidate_ids))
        rows = {row["id"]: row for row in self.store.request_picks(scan_id, requested)}
        results: list[Row] = []
        for candidate_id in requested:
            row = rows.get(candidate_id)
            if row is None or row["state"] == "retired":
                results.append({"candidate_id": candidate_id, "status": "unknown"})
            elif row["run_deleted_at"] is not None:
                results.append({"candidate_id": candidate_id, "status": "deleted"})
            elif row["state"] == "queued":
                results.append(
                    {"candidate_id": candidate_id, "status": "existing", "run_id": row["run_id"]}
                )
            else:
                results.append(self._admit(row))
        return results

    def admit_waiting(self, limit: int = DEFAULT_ADMISSION_BATCH) -> list[Row]:
        return [self._admit(row) for row in self.store.waiting_picks(limit)]

    def _pick_model(self, scanned_with: str) -> str:
        """A recording keeps the model it was scanned with, unless Settings has since moved the editor to another
        source (say from Codex to Claude Code). Then its picks follow Settings, so they never wait on an editor
        the owner stopped using."""
        if self.default_model is None:
            return scanned_with
        current = self.editorial_runtime()
        try:
            same_editor = editorial_runtime_for_model(scanned_with, current) == current
        except ValueError:
            same_editor = False
        return scanned_with if same_editor else self.default_model()

    def _admit(self, candidate: Row) -> Row:
        candidate_id = candidate["id"]
        # The candidate identity is the idempotency key, so retries and concurrent picks
        # converge on one run through the queue's submission commands.
        key = f"scan:{candidate['scan_id']}:{candidate_id}"
        origin = {
            "scan_id": candidate["scan_id"],
            "candidate_id": candidate_id,
            "anchor_ms": candidate["anchor_ms"],
        }
        try:
            request = VideoLinkImport(
                url=candidate["url"],
                model=self._pick_model(candidate["model"]),
                start_ms=candidate["start_ms"],
                end_ms=candidate["end_ms"],
                # Scans made before the setting existed have none and fetch at the default.
                max_height=candidate.get("source_quality") or DEFAULT_SOURCE_QUALITY,
            )
            run = submit_video_link(
                self.queue,
                request,
                key,
                detector_id=self.detector_id,
                ranker_id=self.ranker_id,
                editorial_runtime=self.editorial_runtime(),
                origin=origin,
                admission_guard=lambda conn: self.store.ensure_current_pick(conn, candidate),
            )
        except LookupError:
            return {"candidate_id": candidate_id, "status": "deleted"}
        except QueueCapacityReached:
            log_event(
                logger,
                logging.INFO,
                "scan.pick.waiting",
                scan=candidate["scan_id"],
                candidate=candidate_id,
                reason="queue_capacity",
            )
            self.store.mark_waiting(candidate_id, candidate["picked_at"], "queue_capacity")
            return {"candidate_id": candidate_id, "status": "waiting", "reason": "queue_capacity"}
        except ValueError as error:
            # A rejected submission will not succeed unattended; the owner can pick it again.
            log_event(
                logger,
                logging.WARNING,
                "scan.pick.rejected",
                scan=candidate["scan_id"],
                candidate=candidate_id,
                reason=error,
            )
            self.store.release_pick(candidate_id, candidate["picked_at"], "submission_rejected")
            return {
                "candidate_id": candidate_id,
                "status": "failed",
                "reason": "submission_rejected",
            }
        run_id = str(run["id"])
        self.store.mark_queued(candidate_id, run_id)
        return {"candidate_id": candidate_id, "status": "queued", "run_id": run_id}
