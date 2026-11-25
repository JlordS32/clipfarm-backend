"""The owner-triggered paid test of an API model: one select call on a tiny fixed sample moment."""

from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from clip_factory.app.components import ComponentConfig, create_agent
from clip_factory.features.credentials import SECRET_GROUPS, SecretStore
from clip_factory.features.editorial import (
    EditorialBudgetExhausted,
    EditorialFailure,
    EvidencePacket,
    api_model,
    mark_probed,
    stored_api_models,
)

SAMPLE_DURATION_MS = 8000
SAMPLE_FRAME_SIZE = (90, 160)
SAMPLE_GREY = 40
JPEG = ".jpg"


def _sample_packet(folder: Path) -> EvidencePacket:
    import cv2
    import numpy as np

    frame = folder / "sample-frame.jpg"
    encoded, data = cv2.imencode(JPEG, np.full((*SAMPLE_FRAME_SIZE, 3), SAMPLE_GREY, np.uint8))
    if not encoded:
        raise RuntimeError("Could not encode the sample frame")
    frame.write_bytes(data.tobytes())
    return EvidencePacket(
        packet_id="sample-moment",
        duration_ms=SAMPLE_DURATION_MS,
        source_credit={"creator": "Sample streamer"},
        transcript=[
            {
                "id": "line-1",
                "start_ms": 500,
                "end_ms": 4000,
                "text": "No way, did that car just land on the roof?",
            }
        ],
        candidates=[
            {"id": "candidate-1", "start_ms": 0, "end_ms": SAMPLE_DURATION_MS, "score": 0.9}
        ],
        frames=[{"id": "frame-1", "timestamp_ms": 2000, "file": str(frame)}],
    )


def api_model_probe(secrets: SecretStore) -> Callable[[str], dict[str, Any]]:
    def probe(model: str) -> dict[str, Any]:
        found = api_model(model)
        if found is None:
            raise ValueError("Only API models can be tested here")
        family = found[0]
        offered = {item["id"] for item in stored_api_models(secrets)}
        if family.group == "compatible":
            discovered = secrets.read(SECRET_GROUPS["compatible"]).get("models") or ""
            offered |= {model} if f'"{model}"' in discovered else set()
        if model not in offered:
            raise LookupError("This model is not listed for a saved, checked key")
        agent = create_agent(
            ComponentConfig(editorial_runtime=family.runtime), model, max_calls=1, secrets=secrets
        )
        with TemporaryDirectory(prefix="clipfarm-probe-") as folder:
            try:
                decision = agent.select(_sample_packet(Path(folder)), folder)
            except (EditorialFailure, EditorialBudgetExhausted) as error:
                return {"ok": False, "model": model, "message": str(error)}
        if family.group == "compatible":
            mark_probed(secrets, model)
        executions = getattr(agent, "executions", [])
        return {
            "ok": True,
            "model": model,
            "message": f"Returned a valid editorial decision ({decision.disposition})",
            "usage": executions[-1].get("usage") if executions else None,
        }

    return probe
