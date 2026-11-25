import logging
import subprocess
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Any

from clip_factory.features.capture import CandidateKind, CaptureStore, WindowUnavailable
from clip_factory.features.detection import (
    LiveMomentDetector,
    LiveSignalPolicy,
    LiveSignalRepository,
    LiveSignalState,
    RollingMomentDetector,
    SignalProposal,
)
from clip_factory.features.processing import audio_energy
from clip_factory.infrastructure.logging import log_event

logger = logging.getLogger(__name__)
SEGMENTS_PER_TICK = 4


def _admit_proposal(
    capture: CaptureStore,
    session: dict[str, Any],
    state: LiveSignalState,
    proposal: SignalProposal,
    policy: LiveSignalPolicy,
) -> None:
    session_id, token = session["id"], session["lease_token"]
    evidence = {"latest_signal": asdict(proposal), "epoch": state.epoch, "policy": asdict(policy)}
    pending = capture.windows.pending(session_id, CandidateKind.SIGNAL)
    extendable = any(
        row["candidate_key"] == state.active_key and "admission_state" not in row["evidence"]
        for row in pending
    )
    if (
        state.active_key
        and extendable
        and proposal.start_ms <= state.active_end_ms
        and proposal.end_ms - state.active_start_ms <= policy.maximum_window_ms
        and capture.windows.extend(
            session_id, state.active_key, max(state.active_end_ms, proposal.end_ms), token, evidence
        )
    ):
        state.active_end_ms = max(state.active_end_ms, proposal.end_ms)
        state.last_proposal_ms = proposal.at_ms
        return
    if (
        state.last_proposal_ms is not None
        and proposal.at_ms - state.last_proposal_ms < policy.cooldown_ms
    ):
        return
    if len(pending) >= policy.maximum_pending:
        state.last_issue = "candidate_capacity_reached"
        return
    key = CandidateKind.SIGNAL.key(state.epoch, proposal.at_ms)
    capture.windows.pin(session_id, key, proposal.start_ms, proposal.end_ms, token, evidence)
    state.active_key = key
    state.active_start_ms = proposal.start_ms
    state.active_end_ms = proposal.end_ms
    state.last_proposal_ms = proposal.at_ms


def detect_session(
    repository: LiveSignalRepository,
    capture: CaptureStore,
    session: dict[str, Any],
    work_root: Path,
    *,
    detector: LiveMomentDetector | None = None,
    policy: LiveSignalPolicy | None = None,
) -> int:
    policy = policy or LiveSignalPolicy()
    detector = detector or RollingMomentDetector(policy)
    session_id, token = session["id"], session["lease_token"]
    processed = 0
    work_root.mkdir(parents=True, exist_ok=True)
    with repository.locked(session_id) as state:
        if state is None:
            return 0
        for segment in capture.segments.list_segments(session_id):
            if segment.end_ms <= state.processed_end_ms:
                continue
            if processed >= SEGMENTS_PER_TICK:
                break
            if segment.end_ms - segment.start_ms > policy.maximum_window_ms:
                state.processed_end_ms = segment.end_ms
                state.audio_baseline = []
                state.last_issue = "segment_exceeds_analysis_window"
                processed += 1
                continue
            if not session.get("candidate_enabled", True):
                state.processed_end_ms = segment.end_ms
                state.audio_baseline = []
                state.last_issue = "candidate_admission_paused"
                continue
            key = CandidateKind.ANALYSIS.key(segment.epoch, segment.sequence)
            capture.windows.pin(session_id, key, segment.start_ms, segment.end_ms, token)
            try:
                with tempfile.TemporaryDirectory(dir=work_root, prefix="live-energy-") as scratch:
                    levels = audio_energy(segment.path, Path(scratch))
                for proposal in detector.consume_audio(
                    state, segment.epoch, segment.start_ms, levels
                ):
                    _admit_proposal(capture, session, state, proposal, policy)
                state.processed_end_ms = segment.end_ms
                processed += 1
            except (OSError, subprocess.SubprocessError, WindowUnavailable, ValueError) as error:
                log_event(
                    logger,
                    logging.WARNING,
                    "live.audio.unavailable",
                    session=session_id,
                    start_ms=segment.start_ms,
                    reason=error,
                )
                state.last_issue = "audio_evidence_unavailable"
                state.processed_end_ms = segment.end_ms
                state.audio_baseline = []
                processed += 1
            finally:
                capture.windows.release(session_id, key, token, state="discarded")
    return processed
