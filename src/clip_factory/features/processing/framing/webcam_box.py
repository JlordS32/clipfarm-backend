# Webcam-box geometry adapted from gtavi-claudecode scripts/facecam.py (MIT License, Copyright (c) 2026 Bodila51;
# see THIRD_PARTY_NOTICES.md): a streamer's face that stays put seeds the search, and the webcam overlay is the
# rectangle of static straight borders around it, found on a median of sampled frames where gameplay edges blur out.
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from .opencv import opencv

Image = NDArray[np.uint8]
Box = tuple[int, int, int, int]  # left, top, right, bottom in analysis pixels
Face = tuple[float, float, float, float]  # x, y, width, height in analysis pixels

FRAME_EDGE_PX = 3
SNAP_RANGE_PX = 80
SNAP_SHRINK_PX = 2
COLOUR_STEP = 24.0
BORDER_STEP = 30.0


@dataclass(frozen=True)
class WebcamBox:
    box: Box
    sides_found: int  # borders found as lines; a side docked to the frame edge also counts
    notes: tuple[str, ...]


def stable_face(detections: Sequence[Sequence[Face]]) -> tuple[Face | None, dict[int, Face]]:
    """The face cluster present in the most frames: centres within ~1.3 face widths (streamers sway) and a similar
    size. Game characters move between samples, so they rarely win. Returns the median face and its per-frame hits."""
    flat = [(index, face) for index, faces in enumerate(detections) for face in faces]
    best: dict[int, Face] = {}
    for _, seed in flat:
        members: dict[int, Face] = {}
        seed_x, seed_y = seed[0] + seed[2] / 2, seed[1] + seed[3] / 2
        for index, face in flat:
            dx, dy = seed_x - (face[0] + face[2] / 2), seed_y - (face[1] + face[3] / 2)
            same_face = (dx * dx + dy * dy) ** 0.5 < 1.3 * max(seed[2], face[2]) and 0.6 < face[
                2
            ] / seed[2] < 1.67
            larger = (
                index not in members or face[2] * face[3] > members[index][2] * members[index][3]
            )
            if same_face and larger:
                members[index] = face
        if len(members) > len(best):
            best = members
    if not best:
        return None, {}
    median = np.median(np.array(list(best.values())), axis=0)
    return (float(median[0]), float(median[1]), float(median[2]), float(median[3])), best


def _static_gradients(
    grays: Sequence[NDArray[np.float32]],
) -> tuple[NDArray[np.float32], NDArray[np.float32]]:
    """Median over frames of each frame's gradient magnitude: only edges that never move survive."""
    cv2 = opencv()

    horizontal, vertical = [], []
    for gray in grays:
        blurred = cv2.GaussianBlur(gray, (3, 3), 0)
        horizontal.append(np.abs(cv2.Sobel(blurred, cv2.CV_32F, 1, 0, ksize=3)))
        vertical.append(np.abs(cv2.Sobel(blurred, cv2.CV_32F, 0, 1, ksize=3)))
    gx = np.median(np.array(horizontal), axis=0)
    gy = np.median(np.array(vertical), axis=0)
    # Borders are 2-3 px wide after scaling, so take the strongest response across the line.
    gx = np.maximum(gx, np.maximum(np.roll(gx, 1, 1), np.roll(gx, -1, 1)))
    gy = np.maximum(gy, np.maximum(np.roll(gy, 1, 0), np.roll(gy, -1, 0)))
    return gx.astype(np.float32), gy.astype(np.float32)


def _longest_run(mask: NDArray[np.bool_]) -> int:
    best = current = gap = 0
    for value in mask:
        if value:
            current += 1 + gap
            gap = 0
            best = max(best, current)
        elif current and gap < 4:
            gap += 1
        else:
            current = gap = 0
    return best


def grow_box(frames: Sequence[Image], face: Face) -> WebcamBox | None:
    """Expand from the face to the strongest long static straight line on each side; a side with no line but within
    reach of the frame edge is docked to it. Returns None unless all four sides are placed."""
    cv2 = opencv()

    height, width = frames[0].shape[:2]
    grays = [cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32) for frame in frames]
    gx, gy = _static_gradients(grays)
    fx, fy, fw, fh = face
    cx, cy = fx + fw / 2, fy + fh / 2
    threshold_v = max(20.0, float(np.percentile(gx, 99.0)) * 0.35)
    threshold_h = max(20.0, float(np.percentile(gy, 99.0)) * 0.35)

    def search(
        edges: NDArray[np.float32],
        low: float,
        high: float,
        span: tuple[int, int],
        threshold: float,
        vertical: bool,
    ) -> tuple[int | None, float]:
        limit = width if vertical else height
        candidates: list[tuple[int, float]] = []
        for position in range(max(int(low), 1), min(int(high), limit - 1)):
            line = (
                edges[span[0] : span[1], position]
                if vertical
                else edges[position, span[0] : span[1]]
            )
            mask = line > threshold
            if mask.size == 0 or mask.mean() < 0.4:
                continue
            fraction = _longest_run(mask) / max(1, span[1] - span[0])
            if fraction < 0.4:  # a border is one long straight line, not text or furniture
                continue
            candidates.append((position, fraction * float(line.mean())))
        if not candidates:
            return None, 0.0
        top = max(score for _, score in candidates)
        strong = [item for item in candidates if item[1] >= 0.9 * top]
        # Among near-best lines take the outermost: the overlay frame lies outside lines of the streamer's room.
        outward = low > (cx if vertical else cy)
        return max(strong, key=lambda item: item[0] if outward else -item[0])

    def sides(rows: tuple[int, int], cols: tuple[int, int]) -> list[tuple[int | None, float]]:
        return [
            search(gx, cx - fw * 10, fx - fw * 0.1, rows, threshold_v, True),
            search(gx, fx + fw * 1.1, cx + fw * 10, rows, threshold_v, True),
            search(gy, cy - fh * 4.5, fy - fh * 0.1, cols, threshold_h, False),
            search(gy, fy + fh * 1.1, cy + fh * 4.5, cols, threshold_h, False),
        ]

    rows = (int(max(0, cy - fh * 2.5)), int(min(height, cy + fh * 2.5)))
    cols = (int(max(0, cx - fw * 4)), int(min(width, cx + fw * 4)))
    (left, _), (right, _), (top, _), (bottom, _) = sides(rows, cols)
    # A wide band can reach past a small cam and dilute its border; retry missing sides over the band right
    # around the face, which lies inside the cam, and let the re-judging below correct any furniture line.
    dockable = (
        fx - fw * 10 < FRAME_EDGE_PX,
        cx + fw * 10 > width - FRAME_EDGE_PX,
        cy - fh * 4.5 < FRAME_EDGE_PX,
        cy + fh * 4.5 > height - FRAME_EDGE_PX,
    )
    if any(
        side is None and not dock
        for side, dock in zip((left, right, top, bottom), dockable, strict=True)
    ):
        near = sides(
            (int(max(0, cy - fh * 1.2)), int(min(height, cy + fh * 1.2))),
            (int(max(0, cx - fw * 1.5)), int(min(width, cx + fw * 1.5))),
        )
        left, right, top, bottom = (
            retry[0] if side is None and not dock else side
            for side, retry, dock in zip((left, right, top, bottom), near, dockable, strict=True)
        )
    # Re-judge each line over the box found so far: room furniture and game UI rarely span the whole cam.
    for _ in range(2):
        if None in (left, right, top, bottom):
            break
        assert left is not None and right is not None and top is not None and bottom is not None
        (new_left, _), (new_right, _), (new_top, _), (new_bottom, _) = sides(
            (top, bottom), (left, right)
        )
        left = new_left if new_left is not None else left
        right = new_right if new_right is not None else right
        top = new_top if new_top is not None else top
        bottom = new_bottom if new_bottom is not None else bottom
    found = sum(side is not None for side in (left, right, top, bottom))
    notes: list[str] = []
    if left is None and fx - fw * 10 < FRAME_EDGE_PX:
        left, notes = 0, [*notes, "left docked to frame"]
    if right is None and cx + fw * 10 > width - FRAME_EDGE_PX:
        right, notes = width, [*notes, "right docked to frame"]
    if top is None and cy - fh * 4.5 < FRAME_EDGE_PX:
        top, notes = 0, [*notes, "top docked to frame"]
    if bottom is None and cy + fh * 4.5 > height - FRAME_EDGE_PX:
        bottom, notes = height, [*notes, "bottom docked to frame"]
    if None in (left, right, top, bottom):
        return None
    assert left is not None and right is not None and top is not None and bottom is not None
    snap = 0.01
    left = 0 if left < snap * width else left
    right = width if right > width - snap * width else right
    top = 0 if top < snap * height else top
    bottom = height if bottom > height - snap * height else bottom
    return WebcamBox((left, top, right, bottom), found + len(notes), tuple(notes))


def _edge_profile(
    median: NDArray[np.float32],
    spread: NDArray[np.float32],
    low: int,
    high: int,
    span: tuple[int, int],
    vertical: bool,
) -> tuple[NDArray[np.int64], NDArray[np.float64]]:
    """Score each candidate border position by a colour step that holds along the line and by a change in how much
    the picture moves across it (cam and game move differently)."""
    if not vertical:
        median = median.transpose(1, 0, 2)
        spread = spread.T
    rows_m, rows_s = median[span[0] : span[1]], spread[span[0] : span[1]]
    length = rows_m.shape[1]
    positions = np.arange(max(low, 4), min(high, length - 3))
    if len(positions) == 0:
        return positions, np.zeros(0)
    colour = np.concatenate(
        [np.zeros((rows_m.shape[0], 1, 3), np.float32), np.cumsum(rows_m, axis=1)], axis=1
    )
    after = (colour[:, positions + 3] - colour[:, positions]) / 3
    before = (colour[:, positions] - colour[:, positions - 3]) / 3
    step = np.abs(after - before).sum(axis=2)
    consistency = (step > COLOUR_STEP).mean(axis=0)
    magnitude = np.clip(np.median(step, axis=0) / 45.0, 0, 1)
    motion = np.concatenate(
        [np.zeros((rows_s.shape[0], 1), np.float32), np.cumsum(rows_s, axis=1)], axis=1
    )
    k0, k1 = np.clip(positions - 10, 0, length), np.clip(positions - 2, 0, length)
    k2, k3 = np.clip(positions + 2, 0, length), np.clip(positions + 10, 0, length)
    side_a = (motion[:, k1] - motion[:, k0]) / np.maximum(1, k1 - k0)
    side_b = (motion[:, k3] - motion[:, k2]) / np.maximum(1, k3 - k2)
    relative = np.abs(side_a - side_b) / (side_a + side_b + 2.0)
    return positions, consistency * magnitude + 0.6 * (relative > 0.35).mean(axis=0) * np.clip(
        np.median(relative, axis=0) * 2, 0, 1
    )


def snap_box(frames: Sequence[Image], box: Box, face: Face | None) -> Box:
    """Move each inner side onto the real border (centre of the strongest plateau nearest the face), then a couple of
    pixels inside so no sliver of gameplay remains. Sides docked to the frame edge stay put."""
    cv2 = opencv()

    height, width = frames[0].shape[:2]
    left, top, right, bottom = box
    median = np.asarray(
        cv2.GaussianBlur(np.median(np.array(frames), axis=0).astype(np.float32), (3, 3), 0),
        dtype=np.float32,
    )
    spread = np.asarray(
        cv2.GaussianBlur(
            np.array([cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) for frame in frames])
            .astype(np.float32)
            .std(axis=0),
            (3, 3),
            0,
        ),
        dtype=np.float32,
    )
    box_h, box_w = bottom - top, right - left
    row_span = (int(top + 0.15 * box_h), int(bottom - 0.15 * box_h))
    col_span = (int(left + 0.15 * box_w), int(right - 0.15 * box_w))
    snapped: dict[str, int] = {}
    for name, position, vertical, span in (
        ("left", left, True, row_span),
        ("right", right, True, row_span),
        ("top", top, False, col_span),
        ("bottom", bottom, False, col_span),
    ):
        limit = width if vertical else height
        if position <= FRAME_EDGE_PX or position >= limit - FRAME_EDGE_PX:
            snapped[name] = 0 if position <= FRAME_EDGE_PX else limit
            continue
        positions, scores = _edge_profile(
            median, spread, position - SNAP_RANGE_PX, position + SNAP_RANGE_PX + 1, span, vertical
        )
        if len(positions) == 0 or scores.max() < 0.25:
            snapped[name] = position
            continue
        scores = scores - 0.05 * np.abs(positions - position) / SNAP_RANGE_PX
        # Among strong plateaus the cam border is the one nearest the face; a stronger line further out (minimap,
        # game UI card) lies beyond the cam.
        strong = scores >= 0.9 * scores.max()
        if face is not None:
            fx, fy, fw, fh = face
            inner = {
                "left": fx - 0.3 * fw,
                "right": fx + 1.3 * fw,
                "top": fy - 0.3 * fh,
                "bottom": fy + 1.3 * fh,
            }[name]
            outside = positions < inner if name in ("left", "top") else positions > inner
            if (strong & outside).any():
                strong &= outside
        hits = np.flatnonzero(strong)
        runs = np.split(hits, np.flatnonzero(np.diff(hits) > 1) + 1)
        run = runs[-1] if name in ("left", "top") else runs[0]
        snapped[name] = round((int(positions[run[0]]) + int(positions[run[-1]])) / 2)
    return (
        snapped["left"] if snapped["left"] <= FRAME_EDGE_PX else snapped["left"] + SNAP_SHRINK_PX,
        snapped["top"] if snapped["top"] <= FRAME_EDGE_PX else snapped["top"] + SNAP_SHRINK_PX,
        snapped["right"]
        if snapped["right"] >= width - FRAME_EDGE_PX
        else snapped["right"] - SNAP_SHRINK_PX,
        snapped["bottom"]
        if snapped["bottom"] >= height - FRAME_EDGE_PX
        else snapped["bottom"] - SNAP_SHRINK_PX,
    )


def border_strength(frame: Image, box: Box) -> float | None:
    """How clearly this frame shows the box's border: for each inner side, the share of the line with a colour step,
    and the weakest side decides (a box whose sides fall on room furniture fails on the side that is not a border).
    None when every side is docked to the frame edge, so there is nothing to check."""
    height, width = frame.shape[:2]
    left, top, right, bottom = box
    pixels = frame.astype(np.float32)
    shares: list[float] = []
    for position, vertical, (start, end) in (
        (left, True, (top, bottom)),
        (right, True, (top, bottom)),
        (top, False, (left, right)),
        (bottom, False, (left, right)),
    ):
        limit = width if vertical else height
        if position <= FRAME_EDGE_PX + 3 or position >= limit - FRAME_EDGE_PX - 3:
            continue
        margin = int(0.1 * (end - start))
        start, end = start + margin, end - margin
        best = 0.0
        # The border sits within a few pixels of the box edge, which was pulled slightly inside it.
        for offset in range(position - 5, position + 6):
            if vertical:
                step = np.abs(
                    pixels[start:end, offset + 1 : offset + 4].mean(1)
                    - pixels[start:end, offset - 3 : offset].mean(1)
                )
            else:
                step = np.abs(
                    pixels[offset + 1 : offset + 4, start:end].mean(0)
                    - pixels[offset - 3 : offset, start:end].mean(0)
                )
            best = max(best, float((step.sum(1) > BORDER_STEP).mean()))
        shares.append(best)
    return min(shares) if shares else None
