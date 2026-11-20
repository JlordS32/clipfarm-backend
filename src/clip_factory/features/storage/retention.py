import time
from dataclasses import dataclass
from typing import Any

from filelock import FileLock

from clip_factory.infrastructure.database import Database

from .artifacts import ARTIFACT_ID, FilesystemArtifactStore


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
    with FileLock(str(store.root / ".storage.lock")):
        with db.connection() as connection:
            # Keep registration/review changes outside the short retention transaction.
            connection.execute(
                "LOCK TABLE runs,artifacts,artifact_references IN SHARE ROW EXCLUSIVE MODE"
            )
            eligible = connection.execute(
                "SELECT id FROM runs WHERE state IN ('succeeded','failed','cancelled','expired') "
                "AND approved_revision_id IS NULL AND updated_at<clock_timestamp()-(%s*interval '1 second') "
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
            if connection.execute(
                "SELECT 1 FROM invocations WHERE state IN ('reserved','ambiguous') LIMIT 1"
            ).fetchone():
                return result
            cutoff = time.time() - policy.orphan_seconds
            for path in store.root.iterdir():
                if len(result["artifacts"]) >= policy.batch_size:
                    break
                if not ARTIFACT_ID.fullmatch(path.name) or path.is_symlink() or not path.is_file():
                    continue
                if path.name in protected or path.stat().st_mtime > cutoff:
                    continue
                known = connection.execute(
                    "SELECT id FROM artifacts WHERE id=%s", (path.name,)
                ).fetchone()
                if known is None:
                    result["orphan_candidates"].append(path.name)
                    if not policy.include_orphans:
                        continue
                result["artifacts"].append(path.name)
                if apply:
                    connection.execute(
                        "UPDATE artifacts SET deleted_at=now() WHERE id=%s", (path.name,)
                    )
        if apply:
            for artifact_id in result["artifacts"]:
                store.path_for(artifact_id).unlink(missing_ok=True)

    return result
