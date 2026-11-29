import logging
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from clip_factory.features.capture import CandidateKind, CaptureStore, WindowUnavailable
from clip_factory.features.detection import (
    LIVE_SCORE_MEANING,
    LIVE_SCORE_PRODUCER,
    LiveChatRepository,
    LiveMomentDetector,
    LiveSignalPolicy,
    LiveSignalRepository,
    LiveSignalState,
    RollingMomentDetector,
    SignalProposal,
    whole_second,
)
from clip_factory.features.processing import audio_energy
from clip_factory.infrastructure.logging import log_event

logger = logging.getLogger(__name__)
SEGMENTS_PER_TICK = 4
Clock = Callable[[], datetime]


def _admit_proposal(
    capture: CaptureStore,
    session: dict[str, Any],
    state: LiveSignalState,
    proposal: SignalProposal,
    policy: LiveSignalPolicy,
) -> None:
    session_id, token = session["id"], session["lease_token"]
    evidence = {
        "latest_signal": asdict(proposal),
        "epoch": state.epoch,
        "policy": asdict(policy),
        "score": proposal.score,
        "anchor_ms": proposal.at_ms,
        "score_producer": LIVE_SCORE_PRODUCER,
        "score_meaning": LIVE_SCORE_MEANING,
        "chat": "observed" if proposal.chat_observed else "unavailable",
        "selection": "held",
    }
    pending = capture.windows.pending(session_id, CandidateKind.SIGNAL)
    active = next(
        (
            row
            for row in pending
            if row["candidate_key"] == state.active_key and "admission_state" not in row["evidence"]
        ),
        None,
    )
    if active is not None:
        previous = active["evidence"]
        # A merged window keeps its strongest second as its peak, the earlier one on a tie.
        if previous.get("score", 0) >= proposal.score and "anchor_ms" in previous:
            evidence.update(score=previous["score"], anchor_ms=previous["anchor_ms"])
        if previous.get("chat") == "observed":
            evidence["chat"] = "observed"
        # Windows pinned before ranking existed were materialized as found, so they stay selected.
        evidence["selection"] = previous.get("selection", "selected")
    if (
        state.active_key
        and active is not None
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


def chat_for_segment(
    chat: LiveChatRepository, session_id: str, anchor: datetime, seconds: int, delay_ms: int
) -> list[float | None]:
    """Distinct chatters reacting to each second of a segment: chat trails what it reacts to by the reaction
    delay. A second with no saved activity was not observed."""
    start = whole_second(anchor + timedelta(milliseconds=delay_ms))
    values = chat.between(session_id, start, start + timedelta(seconds=seconds))
    return [values.get(start + timedelta(seconds=offset)) for offset in range(seconds)]


def chat_pending(
    chat: LiveChatRepository,
    session_id: str,
    segment_end: datetime,
    policy: LiveSignalPolicy,
    now: datetime,
) -> bool:
    """Whether live chat is being read but has not yet caught up with this segment's reactions. Analysis waits
    for it, but only so long, so a stalled chat never holds moments back."""
    state = chat.state(session_id)
    if state is None or state["availability"] != "available":
        return False
    needed = segment_end + timedelta(milliseconds=policy.chat_reaction_delay_ms)
    caught_up = state["observed_through"] is not None and state["observed_through"] >= needed
    return not caught_up and now < needed + timedelta(milliseconds=policy.chat_wait_ms)


def detect_session(
    repository: LiveSignalRepository,
    capture: CaptureStore,
    session: dict[str, Any],
    work_root: Path,
    *,
    detector: LiveMomentDetector | None = None,
    policy: LiveSignalPolicy | None = None,
    chat: LiveChatRepository | None = None,
    clock: Clock = lambda: datetime.now(UTC),
) -> int:
    policy = policy or LiveSignalPolicy()
    chat = chat or LiveChatRepository(repository.db)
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
            segment_end = segment.anchor_utc + timedelta(
                milliseconds=segment.end_ms - segment.start_ms
            )
            if chat_pending(chat, session_id, segment_end, policy, clock()):
                break
            key = CandidateKind.ANALYSIS.key(segment.epoch, segment.sequence)
            capture.windows.pin(session_id, key, segment.start_ms, segment.end_ms, token)
            try:
                with tempfile.TemporaryDirectory(dir=work_root, prefix="live-energy-") as scratch:
                    levels = audio_energy(segment.path, Path(scratch))
                chatters = chat_for_segment(
                    chat, session_id, segment.anchor_utc, len(levels), policy.chat_reaction_delay_ms
                )
                for proposal in detector.consume(
                    state, segment.epoch, segment.start_ms, levels, chatters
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
