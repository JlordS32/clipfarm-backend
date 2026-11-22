from collections.abc import Callable
from typing import Annotated, Any

from fastapi import FastAPI, Header

from clip_factory.features.jobs import QueuePolicy
from clip_factory.features.storage import ArtifactStore
from clip_factory.infrastructure.database import Database

from .edit_contracts import MAX_EDIT_KEY_CHARACTERS, ClipEditCommand
from .edits import ClipEdits


def register_edit_routes(
    app: FastAPI,
    db: Database,
    store: ArtifactStore,
    policy: QueuePolicy,
    sanitize: Callable[[Any], Any],
) -> None:
    edits = ClipEdits(db, store, policy)

    @app.get("/v1/clips/{run_id}/edits")
    def inspect_edit(run_id: str) -> Any:
        return sanitize(edits.inspect(run_id))

    @app.post("/v1/clips/{run_id}/edits", status_code=202)
    def request_edit(
        run_id: str,
        command: ClipEditCommand,
        idempotency_key: Annotated[
            str, Header(alias="Idempotency-Key", min_length=1, max_length=MAX_EDIT_KEY_CHARACTERS)
        ],
    ) -> Any:
        return sanitize(edits.submit(run_id, idempotency_key, command))
