"""Moments are held as they are found, then ranked once their interval has closed: the best few are kept for
clipping, within the hourly limit, and the rest let go so their media can expire with the rolling buffer."""

import math
from datetime import UTC, datetime
from typing import Any

from clip_factory.features.capture import CandidateKind, CaptureStore
from clip_factory.features.detection import LiveSignalPolicy, LiveSignalState

MILLISECONDS_PER_HOUR = 3_600_000
Row = dict[str, Any]


def clips_per_hour(session: Row, policy: LiveSignalPolicy) -> int:
    """The limit from the rule that started the recording, else the default."""
    actions = (session.get("automation") or {}).get("actions") or {}
    limit = actions.get("clips_per_hour")
    if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0:
        return limit
    return policy.default_clips_per_hour


def rank(held: list[Row], keep: int) -> tuple[list[Row], list[Row]]:
    """Highest score first; an earlier moment wins a tie, so the same moments always give the same choice."""
    ordered = sorted(
        held,
        key=lambda row: (
            -row["evidence"]["score"],
            row["evidence"]["anchor_ms"],
            row["candidate_key"],
        ),
    )
    return ordered[: max(0, keep)], ordered[max(0, keep) :]


def select_moments(
    capture: CaptureStore,
    session: Row,
    state: LiveSignalState,
    policy: LiveSignalPolicy,
    latest_ms: int,
) -> int:
    """Closes every interval that analysis has passed, plus the open one once a draining session is fully
    analysed. Returns how many moments were kept."""
    session_id, token = session["id"], session["lease_token"]
    interval = policy.selection_interval_ms
    draining = session["state"] == "draining" and state.processed_end_ms >= latest_ms
    held = [
        row
        for row in capture.windows.pending(session_id, CandidateKind.SIGNAL)
        if row["evidence"].get("selection") == "held"
    ]
    if state.selection_through_ms is None:
        first = min((row["evidence"]["anchor_ms"] for row in held), default=state.processed_end_ms)
        state.selection_through_ms = first // interval * interval
    kept = 0
    limit = clips_per_hour(session, policy)
    while True:
        boundary = state.selection_through_ms + interval
        # A moment's window keeps growing until its postroll has been analysed.
        closed = state.processed_end_ms >= boundary + policy.postroll_ms
        if not closed and not draining:
            break
        # A finished stream ranks everything still held, wherever its interval ends.
        group = (
            held if not closed else [row for row in held if row["evidence"]["anchor_ms"] < boundary]
        )
        if group:
            used = capture.windows.selected_since(session_id, boundary - MILLISECONDS_PER_HOUR)
            quota = math.ceil(limit * interval / MILLISECONDS_PER_HOUR)
            room = limit - used
            chosen, dropped = rank(group, min(quota, room))
            # Moments the interval's share would have kept but the full hour did not were cut by the limit.
            cut_by_limit = max(0, min(quota, len(group)) - len(chosen))
            for row in chosen:
                capture.windows.extend(
                    session_id,
                    row["candidate_key"],
                    row["end_ms"],
                    token,
                    {
                        **row["evidence"],
                        "selection": "selected",
                        "selected_at": datetime.now(UTC).isoformat(),
                    },
                )
            for position, row in enumerate(dropped):
                capture.windows.release(
                    session_id,
                    row["candidate_key"],
                    token,
                    state="discarded",
                    reason="hourly_limit" if position < cut_by_limit else "outranked",
                )
            kept += len(chosen)
            held = [row for row in held if row not in group]
        if not closed:
            break
        # Skip quiet stretches in one step rather than one interval at a time.
        next_anchor = min((row["evidence"]["anchor_ms"] for row in held), default=None)
        floor = (state.processed_end_ms - policy.postroll_ms) // interval * interval
        state.selection_through_ms = max(
            boundary,
            min(floor, next_anchor // interval * interval if next_anchor is not None else floor),
        )
    return kept
