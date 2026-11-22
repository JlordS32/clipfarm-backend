import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from clip_factory.features.detection import (
    CandidateRanker,
    MomentDetector,
    validate_proposals,
    validate_ranking,
)
from clip_factory.features.editorial import EvidencePacket, SourceFrameReference
from clip_factory.features.processing import (
    FramingEstimator,
    FramingPlan,
    NormalizedRectangle,
    RecordingBoxOrigin,
    Transcriber,
    Transcript,
    WebcamBoxFramingEstimator,
    audio_energy,
    recording_box_plan,
    sample_frames,
)
from clip_factory.features.storage import ArtifactStore
from clip_factory.limits import SOURCE_WINDOW_MAX_MS


@dataclass(frozen=True)
class PreparedSource:
    packet: EvidencePacket
    source: Path
    transcript: Transcript


def prepare_packet(
    source_id: str,
    store: ArtifactStore,
    transcriber: Transcriber,
    detector: MomentDetector,
    ranker: CandidateRanker,
    work: Path,
    *,
    framing_estimator: FramingEstimator,
    known_webcam_boxes: Sequence[NormalizedRectangle] = (),
    recording_box: tuple[NormalizedRectangle, RecordingBoxOrigin] | None = None,
) -> PreparedSource:
    manifest = json.loads(store.path_for(source_id).read_text(encoding="utf-8"))
    source = store.path_for(manifest["media_artifact_id"])
    duration = int(manifest["media"]["duration_ms"])
    if duration > SOURCE_WINDOW_MAX_MS:
        raise ValueError(
            "Offline prototype accepts at most 120 seconds; import a bounded source window"
        )
    transcript = transcriber.transcribe(source, work.parent / "transcripts")
    if transcript.source_digest != manifest["media_artifact_id"]:
        raise ValueError("Transcript does not match source digest")
    proposals = detector.detect(transcript, audio_energy(source, work), duration)
    validate_proposals(proposals, transcript.source_digest, duration)
    candidates = ranker.rank(list(proposals))
    validate_ranking(proposals, candidates)
    frames = sample_frames(source, work / "source-frames", duration)
    dimensions = (int(manifest["media"]["width"]), int(manifest["media"]["height"]))
    # A webcam box already set for the recording frames every clip of it, since the cam does not move; otherwise
    # estimate. Estimators that remember a creator's webcam box take the earlier boxes; older estimators ignore them.
    recorded = (
        recording_box_plan(
            transcript.source_digest,
            *dimensions,
            [(str(item["id"]), int(str(item["timestamp_ms"]))) for item in frames],
            *recording_box,
        )
        if recording_box is not None
        else None
    )
    framing = recorded or (
        framing_estimator.estimate_with_hints(
            frames, transcript.source_digest, *dimensions, known_webcam_boxes
        )
        if isinstance(framing_estimator, WebcamBoxFramingEstimator)
        else framing_estimator.estimate(frames, transcript.source_digest, *dimensions)
    )
    framing = FramingPlan.model_validate(framing.model_dump())
    if framing.source_digest != transcript.source_digest or (
        framing.source_width,
        framing.source_height,
    ) != (int(manifest["media"]["width"]), int(manifest["media"]["height"])):
        raise ValueError("Framing estimate does not match the prepared source")
    packet = EvidencePacket(
        packet_id=source_id,
        duration_ms=duration,
        source_credit={
            **manifest["credit"],
            **(
                {"capture_context": manifest["capture_context"]}
                if "capture_context" in manifest
                else {}
            ),
        },
        transcript=[{"id": f"word-{i}", **w.model_dump()} for i, w in enumerate(transcript.words)],
        frames=frames,
        source_digest=transcript.source_digest,
        framing=framing,
        source_frames=tuple(
            SourceFrameReference(
                frame_id=str(item["id"]), timestamp_ms=int(str(item["timestamp_ms"]))
            )
            for item in frames
        ),
        candidates=[candidate.model_dump() for candidate in candidates],
    )
    (work / "packet.json").write_text(packet.model_dump_json(indent=2), encoding="utf-8")
    return PreparedSource(packet, source, transcript)
