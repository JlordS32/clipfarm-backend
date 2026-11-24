from collections.abc import Callable
from uuid import uuid4

from psycopg import Connection
from psycopg.types.json import Jsonb

from clip_factory.features.streamers import bind_run_profile, lock_profiles
from clip_factory.infrastructure.database import Database

from .errors import QueueCapacityReached
from .policy import QueuePolicy
from .records import ARTIFACT_PATTERN, Row, lock_admission, record_event, register_accounts


def submit(
    db: Database,
    policy: QueuePolicy,
    source_id: str,
    source_metadata: Row,
    snapshot: Row,
    stream_key: str,
    idempotency_key: str,
    *,
    editorial_provider: str,
    admission_guard: Callable[[Connection[Row]], None] | None = None,
) -> Row:
    if not all((source_id, stream_key, idempotency_key)):
        raise ValueError("Source, stream and idempotency key are required")
    with db.connection() as connection:
        lock_admission(connection)
        lock_profiles(connection)
        if admission_guard is not None:
            admission_guard(connection)
        previous = connection.execute(
            "SELECT r.* FROM runs r JOIN submission_commands c ON c.run_id=r.id WHERE c.idempotency_key=%s",
            (idempotency_key,),
        ).fetchone()
        if previous:
            if previous["deleted_at"] is not None or previous["clip_deleted_at"] is not None:
                raise ValueError("Idempotency key belongs to removed work")
            if (
                previous["source_id"] != source_id
                or previous["snapshot"] != snapshot
                or previous["stream_key"] != stream_key
                or previous["editorial_provider"] != editorial_provider
            ):
                raise ValueError("Idempotency key already belongs to a different command")
            return previous
        previous = connection.execute(
            "SELECT * FROM runs WHERE source_id=%s AND snapshot=%s AND stream_key=%s "
            "AND deleted_at IS NULL AND clip_deleted_at IS NULL",
            (source_id, Jsonb(snapshot), stream_key),
        ).fetchone()
        if previous:
            if previous["editorial_provider"] != editorial_provider:
                raise ValueError("Editorial runtime changed provider")
            connection.execute(
                "INSERT INTO submission_commands(idempotency_key,run_id) VALUES(%s,%s)",
                (idempotency_key, previous["id"]),
            )
            return previous
        ensure_submission_capacity(connection, policy, stream_key)
        connection.execute(
            "INSERT INTO streams(stream_key) VALUES(%s) ON CONFLICT DO NOTHING", (stream_key,)
        )
        run_id = str(uuid4())
        source_metadata, profile_id = bind_run_profile(connection, source_metadata)
        register_accounts(connection, [editorial_provider])
        connection.execute(
            "INSERT INTO runs(id,idempotency_key,source_id,source_metadata,snapshot,stream_key,profile_id,editorial_provider) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                run_id,
                idempotency_key,
                source_id,
                Jsonb(source_metadata),
                Jsonb(snapshot),
                stream_key,
                profile_id,
                editorial_provider,
            ),
        )
        register_artifacts(connection, run_id, source_metadata.get("artifacts", []), "source")
        connection.execute(
            "INSERT INTO submission_commands(idempotency_key,run_id) VALUES(%s,%s)",
            (idempotency_key, run_id),
        )
        connection.execute(
            "INSERT INTO jobs(run_id,stage,revision) VALUES(%s,'prepare',0)", (run_id,)
        )
        record_event(connection, run_id, "submitted")
        row = connection.execute("SELECT * FROM runs WHERE id=%s", (run_id,)).fetchone()
        assert row is not None
        return row


def ensure_submission_capacity(
    connection: Connection[Row], policy: QueuePolicy, stream_key: str
) -> None:
    counts = connection.execute(
        "SELECT count(*) AS total, count(*) FILTER(WHERE stream_key=%s) AS stream "
        "FROM runs WHERE state NOT IN ('succeeded','failed','cancelled','expired')",
        (stream_key,),
    ).fetchone()
    assert counts is not None
    if counts["total"] >= policy.max_backlog or counts["stream"] >= policy.max_stream_backlog:
        raise QueueCapacityReached("Queue admission capacity reached")


def register_artifacts(
    connection: Connection[Row], run_id: str, artifacts: list[Row], purpose: str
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
