import json
from pathlib import Path

from clip_factory.features.detection import (
    CandidateRanker,
    MomentDetector,
    validate_proposals,
    validate_ranking,
)
from clip_factory.features.editorial import EvidencePacket
from clip_factory.features.processing import Transcriber, audio_energy, sample_frames
from clip_factory.features.storage import ArtifactStore


def prepare_packet(
    source_id: str,
    store: ArtifactStore,
    transcriber: Transcriber,
    detector: MomentDetector,
    ranker: CandidateRanker,
    work: Path,
) -> tuple[EvidencePacket, Path]:
    manifest = json.loads(store.path_for(source_id).read_text(encoding="utf-8"))
    source = store.path_for(manifest["media_artifact_id"])
    duration = int(manifest["media"]["duration_ms"])
    max_source_ms = 120000
    if duration > max_source_ms:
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
    packet = EvidencePacket(
        packet_id=source_id,
        duration_ms=duration,
        source_credit=manifest["credit"],
        transcript=[{"id": f"word-{i}", **w.model_dump()} for i, w in enumerate(transcript.words)],
        frames=sample_frames(source, work / "source-frames", duration),
        candidates=[candidate.model_dump() for candidate in candidates],
    )
    (work / "packet.json").write_text(packet.model_dump_json(indent=2), encoding="utf-8")
    return packet, source
