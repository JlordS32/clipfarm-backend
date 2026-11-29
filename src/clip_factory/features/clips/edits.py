from typing import Any

from psycopg import Connection
from psycopg.types.json import Jsonb

from clip_factory.features.editorial import Decision, EvidencePacket, with_recording_box
from clip_factory.features.jobs import (
    QueuePolicy,
    clip_duration_limit,
    ensure_submission_capacity,
    lock_admission,
    record_event,
)
from clip_factory.features.processing import NormalizedRectangle, Transcript
from clip_factory.features.scans import recording_webcam_box
from clip_factory.features.storage import ArtifactStore
from clip_factory.infrastructure.database import Database

from .edit_contracts import ClipEditCommand, allowed_layouts, owner_edit_decision

Row = dict[str, Any]
EDITABLE_STATES = frozenset({"succeeded", "failed", "cancelled", "expired"})
EDIT_HISTORY_LIMIT = 25
EDIT_SELECT = (
    "SELECT e.id,e.run_id,e.base_revision_id,e.job_id,e.changes,e.created_at,"
    "j.revision,j.status AS state,j.attempts,v.id AS published_revision_id "
    "FROM clip_edit_requests e JOIN jobs j ON j.id=e.job_id "
    "LEFT JOIN clip_revisions v ON v.run_id=e.run_id AND v.revision=j.revision "
)


class ClipEdits:
    def __init__(self, db: Database, store: ArtifactStore, policy: QueuePolicy) -> None:
        self.db = db
        self.store = store
        self.policy = policy

    def inspect(self, run_id: str) -> Row:
        with self.db.connection() as connection:
            run = self._clip(connection, run_id)
            requests = connection.execute(
                EDIT_SELECT + "WHERE e.run_id=%s ORDER BY e.id DESC LIMIT %s",
                (run_id, EDIT_HISTORY_LIMIT),
            ).fetchall()
            clip_box = _revision_webcam_box(connection, run)
            try:
                packet, transcript = self._inputs(connection, run, clip_box)
            except ValueError:
                return {
                    "current_revision_id": run["current_revision_id"],
                    "can_edit": False,
                    "reason": "source_unavailable",
                    "requests": requests,
                }
            captions = _revision_captions(connection, run)
            recording = recording_webcam_box(connection, run["id"])
            return {
                "current_revision_id": run["current_revision_id"],
                "can_edit": run["state"] in EDITABLE_STATES,
                "source_duration_ms": packet.duration_ms,
                "max_duration_ms": clip_duration_limit(run["context"]),
                "allowed_layouts": allowed_layouts(packet),
                "current_decision": run["decision"],
                # This clip's own box wins over its recording's, since a streamer can move the cam mid-stream.
                "webcam_box": shown.model_dump()
                if (shown := clip_box or (recording[0] if recording else None))
                else None,
                "webcam_box_scope": "clip" if clip_box else "recording" if recording else None,
                "captions": captions
                if captions is not None
                else [word.model_dump() for word in transcript.words],
                "requests": requests,
            }

    def submit(self, run_id: str, key: str, command: ClipEditCommand) -> Row:
        if not key.strip():
            raise ValueError("An idempotency key is required")
        with self.db.connection() as connection:
            lock_admission(connection)
            run = self._clip(connection, run_id, lock=True)
            changes = command.changes()
            previous = connection.execute(
                EDIT_SELECT + "WHERE e.run_id=%s AND e.idempotency_key=%s", (run_id, key)
            ).fetchone()
            if previous is not None:
                if (
                    previous["base_revision_id"] != command.expected_revision_id
                    or previous["changes"] != changes
                ):
                    raise ValueError("Idempotency key already belongs to another edit")
                return previous
            if run["current_revision_id"] != command.expected_revision_id:
                raise ValueError("Clip revision is no longer current")
            if run["state"] not in EDITABLE_STATES:
                raise ValueError("Clip already has pending work")
            ensure_submission_capacity(connection, self.policy, run["stream_key"])
            # A new box replaces this clip's box; otherwise the clip keeps the one its current revision used.
            clip_box = command.webcam_box or _revision_webcam_box(connection, run)
            packet, _ = self._inputs(connection, run, clip_box)
            decision = owner_edit_decision(
                Decision.model_validate(run["decision"]),
                command,
                packet,
                max_duration_ms=clip_duration_limit(run["context"]),
            )
            captions = (
                [cue.model_dump() for cue in command.captions]
                if command.captions is not None
                else _revision_captions(connection, run)
            )
            job = connection.execute(
                "INSERT INTO jobs(run_id,stage,revision) "
                "SELECT %s,'render',COALESCE(MAX(revision),0)+1 FROM jobs WHERE run_id=%s "
                "RETURNING id,revision",
                (run_id, run_id),
            ).fetchone()
            assert job is not None
            request = connection.execute(
                "INSERT INTO clip_edit_requests(run_id,base_revision_id,job_id,idempotency_key,"
                "changes,edit_decision,captions,webcam_box) VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                (
                    run_id,
                    command.expected_revision_id,
                    job["id"],
                    key,
                    Jsonb(changes),
                    Jsonb(decision.model_dump()),
                    Jsonb(captions) if captions is not None else None,
                    Jsonb(clip_box.model_dump()) if clip_box is not None else None,
                ),
            ).fetchone()
            assert request is not None
            connection.execute(
                "UPDATE runs SET state='queued',updated_at=now() WHERE id=%s", (run_id,)
            )
            record_event(
                connection,
                run_id,
                "clip_edit_queued",
                {"edit_id": request["id"], "base_revision_id": command.expected_revision_id},
            )
            result = connection.execute(EDIT_SELECT + "WHERE e.id=%s", (request["id"],)).fetchone()
            assert result is not None
            return result

    @staticmethod
    def _clip(connection: Connection[Row], run_id: str, *, lock: bool = False) -> Row:
        query = (
            "SELECT r.*,c.decision,c.revision AS current_revision_number FROM runs r "
            "JOIN clip_revisions c ON c.id=r.current_revision_id WHERE r.id=%s "
            "AND r.deleted_at IS NULL AND r.clip_deleted_at IS NULL AND r.clip_archived_at IS NULL"
        )
        run = connection.execute(query + (" FOR UPDATE OF r" if lock else ""), (run_id,)).fetchone()
        if run is None:
            raise LookupError("Clip not found")
        return run

    def _inputs(
        self, connection: Connection[Row], run: Row, clip_box: NormalizedRectangle | None = None
    ) -> tuple[EvidencePacket, Transcript]:
        context = run["context"]
        media_id = run["source_metadata"].get("media_artifact_id")
        packet_id = context.get("packet_artifact_id")
        transcript_id = context.get("transcript_artifact_id")
        artifact_ids = {media_id, packet_id, transcript_id}
        if None in artifact_ids:
            raise ValueError("Clip source or prepared evidence is unavailable")
        registered = connection.execute(
            "SELECT a.id FROM artifact_references ref JOIN artifacts a ON a.id=ref.artifact_id "
            "WHERE ref.run_id=%s AND a.id=ANY(%s) AND a.deleted_at IS NULL",
            (run["id"], sorted(artifact_ids)),
        ).fetchall()
        if {row["id"] for row in registered} != artifact_ids:
            raise ValueError("Clip source or prepared evidence is unavailable")
        try:
            if not self.store.path_for(media_id).is_file():
                raise FileNotFoundError
            packet = EvidencePacket.model_validate_json(
                self.store.path_for(packet_id).read_text(encoding="utf-8")
            )
            transcript = Transcript.model_validate_json(
                self.store.path_for(transcript_id).read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            raise ValueError("Clip source or prepared evidence is unavailable") from None
        if packet.source_digest != media_id or transcript.source_digest != media_id:
            raise ValueError("Clip source or prepared evidence is unavailable")
        # Clips prepared before their recording's webcam box was found or drawn still get the facecam layouts.
        box = recording_webcam_box(connection, run["id"])
        packet = with_recording_box(packet, *(box or (None, None)))
        if clip_box is not None:
            packet = with_recording_box(packet, clip_box, "owner")
        return packet, transcript


def _revision_webcam_box(connection: Connection[Row], run: Row) -> NormalizedRectangle | None:
    """The webcam box the owner set for this clip, as its current revision rendered with it."""
    row = connection.execute(
        "SELECT e.webcam_box FROM clip_edit_requests e JOIN jobs j ON j.id=e.job_id "
        "WHERE e.run_id=%s AND j.revision=%s",
        (run["id"], run["current_revision_number"]),
    ).fetchone()
    return (
        NormalizedRectangle.model_validate(row["webcam_box"]) if row and row["webcam_box"] else None
    )


def _revision_captions(connection: Connection[Row], run: Row) -> list[dict[str, Any]] | None:
    row = connection.execute(
        "SELECT e.captions FROM clip_edit_requests e JOIN jobs j ON j.id=e.job_id "
        "WHERE e.run_id=%s AND j.revision=%s",
        (run["id"], run["current_revision_number"]),
    ).fetchone()
    return row["captions"] if row else None
