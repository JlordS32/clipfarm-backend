import time
from dataclasses import asdict, dataclass
from typing import Any

from clip_factory.features.jobs import PASS_PREDICATE, lock_admission, record_event
from clip_factory.infrastructure.database import Database

from .artifacts import ARTIFACT_ID, FilesystemArtifactStore
from .deletion import reclaim_artifacts, stage_writes_in_flight


@dataclass(frozen=True)
class RetentionPolicy:
    completed_seconds: int = 604800
    orphan_seconds: int = 86400
    batch_size: int = 100
    include_orphans: bool = False


def cleanup_artifacts(
    db: Database,
    store: FilesystemArtifactStore,
    apply: bool = False,
    policy: RetentionPolicy | None = None,
) -> dict[str, Any]:
    policy = policy or RetentionPolicy()
    result: dict[str, Any] = {
        "dry_run": not apply,
        "expired_runs": [],
        "artifacts": [],
        "orphan_candidates": [],
    }
    with store.lock():
        with db.connection() as connection:
            lock_admission(connection)
            # Keep registration/review changes outside the short retention transaction.
            connection.execute(
                "LOCK TABLE runs,artifacts,artifact_references IN SHARE ROW EXCLUSIVE MODE"
            )
            eligible = connection.execute(
                "SELECT id FROM runs WHERE state IN ('succeeded','failed','cancelled','expired') "
                "AND deleted_at IS NULL AND approved_revision_id IS NULL "
                f"AND ({PASS_PREDICATE}) IS NOT TRUE "
                "AND updated_at<clock_timestamp()-(%s*interval '1 second') "
                "AND NOT EXISTS(SELECT 1 FROM jobs j JOIN invocations i ON i.job_id=j.id "
                "WHERE j.run_id=runs.id AND i.state IN ('reserved','ambiguous')) ORDER BY updated_at LIMIT %s",
                (policy.completed_seconds, policy.batch_size),
            ).fetchall()
            result["expired_runs"] = [row["id"] for row in eligible]
            if apply:
                for run in eligible:
                    connection.execute("UPDATE runs SET state='expired' WHERE id=%s", (run["id"],))
                    connection.execute(
                        "DELETE FROM artifact_references WHERE run_id=%s", (run["id"],)
                    )
            protected = {
                row["artifact_id"]
                for row in connection.execute(
                    "SELECT DISTINCT artifact_id FROM artifact_references"
                ).fetchall()
            }
            if not apply:
                removable = set(result["expired_runs"])
                protected = {
                    row["artifact_id"]
                    for row in connection.execute(
                        "SELECT DISTINCT artifact_id,run_id FROM artifact_references"
                    ).fetchall()
                    if row["run_id"] not in removable
                }
            cutoff = time.time() - policy.orphan_seconds
            in_flight = stage_writes_in_flight(connection) or bool(
                connection.execute(
                    "SELECT 1 FROM invocations WHERE state IN ('reserved','ambiguous') LIMIT 1"
                ).fetchone()
            )
            for path in store.root.iterdir():
                if len(result["artifacts"]) >= policy.batch_size:
                    break
                if not ARTIFACT_ID.fullmatch(path.name) or path.is_symlink() or not path.is_file():
                    continue
                if path.name in protected or in_flight:
                    continue
                known = connection.execute(
                    "SELECT deleted_at FROM artifacts WHERE id=%s", (path.name,)
                ).fetchone()
                # A tombstone may be younger than our orphan grace period. Reclaim it once
                # no stage can have stored the same digest without registering it yet.
                if (known is None or known["deleted_at"] is None) and path.stat().st_mtime > cutoff:
                    continue
                if known is None:
                    result["orphan_candidates"].append(path.name)
                    if not policy.include_orphans:
                        continue
                result["artifacts"].append(path.name)
                if apply:
                    connection.execute(
                        "UPDATE artifacts SET deleted_at=now() WHERE id=%s", (path.name,)
                    )
            if apply and (result["expired_runs"] or result["artifacts"]):
                record_event(connection, None, "storage_cleaned")
        if apply and result["artifacts"]:
            result.update(asdict(reclaim_artifacts(store, result["artifacts"])))

    return result
