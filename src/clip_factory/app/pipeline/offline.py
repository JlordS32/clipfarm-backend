import json
import subprocess
import time
from pathlib import Path
from uuid import uuid4

from clip_factory.app.pipeline.editing import edit_until_review
from clip_factory.app.pipeline.preparation import prepare_packet
from clip_factory.features.detection import CandidateRanker, MomentDetector
from clip_factory.features.editorial import EditorialAgent, validate_decision
from clip_factory.features.imports import PIPELINE_VERSION
from clip_factory.features.processing import (
    FRAME_SAMPLER_ID,
    FRAMING_PRODUCER,
    ClipRenderer,
    FramingEstimator,
    Transcriber,
)
from clip_factory.features.storage import ArtifactStore


def run_pipeline(
    source_id: str,
    store: ArtifactStore,
    transcriber: Transcriber,
    detector: MomentDetector,
    ranker: CandidateRanker,
    agent: EditorialAgent,
    renderer: ClipRenderer,
    root: Path,
    *,
    framing_estimator: FramingEstimator,
    component_ids: dict[str, str] | None = None,
) -> Path:
    work = root.resolve() / str(uuid4())
    work.mkdir(parents=True)
    report: dict[str, object] = {
        "source_id": source_id,
        "status": "preparing",
        "owner_approved": False,
        "detector": type(detector).__name__,
        "ranker": type(ranker).__name__,
        "renderer": type(renderer).__name__,
        "agent": type(agent).__name__,
        "model": str(getattr(agent, "model", "test-adapter")),
        "pipeline_version": PIPELINE_VERSION,
        "framing_estimator_id": FRAMING_PRODUCER,
        "frame_sampler_id": FRAME_SAMPLER_ID,
        "component_ids": component_ids or {},
    }
    started = time.monotonic()
    try:
        prepared = prepare_packet(
            source_id,
            store,
            transcriber,
            detector,
            ranker,
            work,
            framing_estimator=framing_estimator,
        )
        packet = prepared.packet
        report["source_credit"] = packet.source_credit
        report["source_digest"] = packet.source_digest
        report["framing"] = packet.framing.model_dump() if packet.framing is not None else None
        report["preparation_seconds"] = round(time.monotonic() - started, 3)
        try:
            decision = agent.select(packet, str(work / "editorial"))
            validate_decision(decision, packet)
        except ValueError:
            decision = agent.select(packet, str(work / "editorial"))
            validate_decision(decision, packet)
        report["decision"] = decision.model_dump()
        report["status"] = decision.disposition
        if decision.disposition == "keep":
            report.update(
                edit_until_review(
                    prepared.source,
                    prepared.transcript,
                    decision,
                    packet,
                    renderer,
                    agent,
                    store,
                    work,
                )
            )

    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
        report.update(status="needs_review", error=str(error))
    finally:
        report["elapsed_seconds"] = round(time.monotonic() - started, 3)
        report["editorial_calls"] = agent.calls
        report["editorial_executions"] = getattr(agent, "executions", [])
        path = work / "report.json"
        path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return path
