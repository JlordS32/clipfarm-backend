from collections.abc import Iterable

from clip_factory.features.detection import SignalProposal
from clip_factory.limits import SOURCE_WINDOW_MAX_MS

from .contracts import CandidateWindow


def merge_proposals(
    open_window: CandidateWindow | None,
    proposals: Iterable[SignalProposal],
    duration_ms: int,
    floor_ms: int = 0,
) -> tuple[CandidateWindow | None, list[CandidateWindow], int]:
    # Returns the window still open for extension, every window touched (so the caller persists
    # updates and inserts together) and the new floor: the end of the latest candidate, below
    # which no new window may start. Detector state carries across chunk boundaries, so a
    # moment spanning two chunks extends one window instead of duplicating it.
    touched: list[CandidateWindow] = []
    for proposal in proposals:
        end_ms = min(proposal.end_ms, duration_ms)
        if open_window is not None and proposal.at_ms <= open_window.end_ms:
            # Speech and music trigger almost every second, so a window follows its strongest
            # peak instead of growing with every signal; that keeps candidates focused.
            open_window.signals += 1
            if proposal.strength > open_window.strength:
                open_window.strength = proposal.strength
                open_window.anchor_ms = proposal.at_ms
                open_window.end_ms = max(open_window.end_ms, end_ms)
                # Rising peaks slide the window forward so it stays one bounded source window.
                open_window.start_ms = max(
                    open_window.start_ms, open_window.end_ms - SOURCE_WINDOW_MAX_MS
                )
        else:
            # Activity past the latest candidate starts a new one that never overlaps it.
            start_ms = max(proposal.start_ms, floor_ms)
            # A signal before the floor is already inside an earlier, possibly picked, candidate.
            if proposal.at_ms < start_ms or end_ms <= start_ms:
                continue
            open_window = CandidateWindow(
                start_ms=start_ms,
                end_ms=end_ms,
                anchor_ms=proposal.at_ms,
                strength=proposal.strength,
                signals=1,
            )
        floor_ms = max(floor_ms, open_window.end_ms)
        if not any(window is open_window for window in touched):
            touched.append(open_window)
    return open_window, touched, floor_ms
