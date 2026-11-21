from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING
from uuid import uuid4

from psycopg import Connection
from psycopg.types.json import Jsonb

from .records import ADMISSION_LOCK, ARTIFACT_PATTERN, Row, event

if TYPE_CHECKING:
    from .queue import JobQueue


def submit(
    queue: JobQueue,
    source_id: str,
    source_metadata: Row,
    snapshot: Row,
    stream_key: str,
    idempotency_key: str,
    *,
    admission_guard: Callable[[Connection[Row]], None] | None = None,
) -> Row:
    if not all((source_id, stream_key, idempotency_key)):
        raise ValueError("Source, stream and idempotency key are required")
    with queue.db.connection() as connection:
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (ADMISSION_LOCK,))
        if admission_guard is not None:
            admission_guard(connection)
        previous = connection.execute(
            "SELECT r.* FROM runs r JOIN submission_commands c ON c.run_id=r.id WHERE c.idempotency_key=%s",
            (idempotency_key,),
        ).fetchone()
        if previous:
            if (
                previous["source_id"] != source_id
                or previous["snapshot"] != snapshot
                or previous["stream_key"] != stream_key
            ):
                raise ValueError("Idempotency key already belongs to a different command")
            return previous
        previous = connection.execute(
            "SELECT * FROM runs WHERE source_id=%s AND snapshot=%s AND stream_key=%s",
            (source_id, Jsonb(snapshot), stream_key),
        ).fetchone()
        if previous:
            connection.execute(
                "INSERT INTO submission_commands(idempotency_key,run_id) VALUES(%s,%s)",
                (idempotency_key, previous["id"]),
            )
            return previous
        counts = connection.execute(
            "SELECT count(*) AS total, count(*) FILTER(WHERE stream_key=%s) AS stream FROM runs WHERE state NOT IN ('succeeded','failed','cancelled','expired')",
            (stream_key,),
        ).fetchone()
        assert counts is not None
        if (
            counts["total"] >= queue.policy.max_backlog
            or counts["stream"] >= queue.policy.max_stream_backlog
        ):
            raise ValueError("Queue admission capacity reached")
        connection.execute(
            "INSERT INTO streams(stream_key) VALUES(%s) ON CONFLICT DO NOTHING", (stream_key,)
        )
        run_id = str(uuid4())
        connection.execute(
            "INSERT INTO runs(id,idempotency_key,source_id,source_metadata,snapshot,stream_key) VALUES(%s,%s,%s,%s,%s,%s)",
            (
                run_id,
                idempotency_key,
                source_id,
                Jsonb(source_metadata),
                Jsonb(snapshot),
                stream_key,
            ),
        )
        queue._artifacts(connection, run_id, source_metadata.get("artifacts", []), "source")
        connection.execute(
            "INSERT INTO submission_commands(idempotency_key,run_id) VALUES(%s,%s)",
            (idempotency_key, run_id),
        )
        connection.execute(
            "INSERT INTO jobs(run_id,stage,revision) VALUES(%s,'prepare',0)", (run_id,)
        )
        event(connection, run_id, "submitted")
        row = connection.execute("SELECT * FROM runs WHERE id=%s", (run_id,)).fetchone()
        assert row is not None
        return row


def _artifacts(
    queue: JobQueue, connection: Connection[Row], run_id: str, artifacts: list[Row], purpose: str
) -> None:
    for artifact in artifacts:
        if (
            not ARTIFACT_PATTERN.fullmatch(artifact["id"])
            or not isinstance(artifact["size_bytes"], int)
            or artifact["size_bytes"] < 0
        ):
            raise ValueError("Invalid registered artifact")
        connection.execute(
            "INSERT INTO artifacts(id,size_bytes,kind) VALUES(%s,%s,%s) ON CONFLICT(id) DO UPDATE SET deleted_at=NULL",
            (artifact["id"], artifact["size_bytes"], artifact["kind"]),
        )
        stored = connection.execute(
            "SELECT size_bytes FROM artifacts WHERE id=%s", (artifact["id"],)
        ).fetchone()
        if stored is None or stored["size_bytes"] != artifact["size_bytes"]:
            raise ValueError("Artifact digest has conflicting size")
        connection.execute(
            "INSERT INTO artifact_references(run_id,artifact_id,purpose) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING",
            (run_id, artifact["id"], purpose),
        )
