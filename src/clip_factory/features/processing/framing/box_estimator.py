from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np

from .contracts import (
    FRAMING_ESTIMATOR_ID,
    SOURCE_DIGEST,
    FaceDetectionUnavailable,
    FaceObservation,
    FramingEvidence,
    FramingPlan,
    NormalizedRectangle,
)
from .opencv import opencv
from .policy import DEFAULT_FRAMING_POLICY, FramingPolicy
from .webcam_box import Box, Face, Image, border_strength, grow_box, snap_box, stable_face

FaceFinder = Callable[[Image], list[Face]]

ANALYSIS_WIDTH = 1280
BOX_CONFIDENCE_MEANING = "share of sampled frames showing the webcam border or the streamer inside it; not webcam probability"


class WebcamBoxFramingEstimator:
    """v3: find the webcam overlay box, not just a face. A face that stays put (YuNet) seeds a search for the static
    straight borders around it; a box is accepted only when its border or the streamer shows in most frames. Webcams
    do not move within a stream, so boxes found confidently for the same creator before (`known_boxes`) are reused when
    no face is visible, after checking their border is still there."""

    def __init__(
        self, faces: FaceFinder | None = None, policy: FramingPolicy = DEFAULT_FRAMING_POLICY
    ) -> None:
        self.policy = policy
        self._faces = faces

    def estimate(
        self, frames: list[dict[str, object]], source_digest: str, width: int, height: int
    ) -> FramingPlan:
        return self.estimate_with_hints(frames, source_digest, width, height, ())

    def estimate_with_hints(
        self,
        frames: list[dict[str, object]],
        source_digest: str,
        width: int,
        height: int,
        known_boxes: Sequence[NormalizedRectangle],
    ) -> FramingPlan:
        if not SOURCE_DIGEST.fullmatch(source_digest) or width <= 0 or height <= 0:
            raise ValueError("Framing requires source identity and positive dimensions")
        evidence: list[FramingEvidence] = []

        def plan(
            reason: str, rectangle: NormalizedRectangle | None = None, support: int = 0
        ) -> FramingPlan:
            return FramingPlan(
                producer=FRAMING_ESTIMATOR_ID,
                source_digest=source_digest,
                source_width=width,
                source_height=height,
                supported=rectangle is not None,
                webcam_rect=rectangle,
                confidence=support / len(evidence) if evidence and rectangle is not None else 0.0,
                confidence_meaning=BOX_CONFIDENCE_MEANING,
                support_count=support,
                sample_count=len(evidence),
                evidence=evidence,
                reason=reason,
            )

        try:
            samples = self._samples(frames, source_digest)
        except ValueError:
            return plan("invalid_sample_metadata")
        images: list[Image] = []
        for identifier, timestamp, path in samples:
            image = self._read(path, width, height)
            if image is None:
                evidence.append(
                    FramingEvidence(
                        frame_id=identifier, timestamp_ms=timestamp, observation="unreadable"
                    )
                )
                continue
            images.append(image)
        if evidence:
            return plan("unreadable_sample")
        if len(samples) < self.policy.minimum_samples:
            return plan("insufficient_distinct_samples")
        if samples[-1][1] - samples[0][1] < self.policy.minimum_span_ms:
            return plan("insufficient_temporal_span")
        try:
            find_faces = self._faces or self._default_faces()
            detections = [find_faces(image) for image in images]
        except FaceDetectionUnavailable:
            evidence.extend(
                FramingEvidence(
                    frame_id=identifier, timestamp_ms=timestamp, observation="unreadable"
                )
                for identifier, timestamp, _ in samples
            )
            return plan("face_detector_unavailable")

        analysis_h, analysis_w = images[0].shape[:2]
        face, hits = stable_face(detections)
        candidates: list[tuple[str, Box]] = []
        if face is not None and len(hits) >= max(3, len(images) // 2):
            grown = grow_box(images, face)
            if grown is not None and self._sane(grown.box, face, analysis_w, analysis_h):
                candidates.append(("webcam_box_found", snap_box(images, grown.box, face)))
        candidates.extend(
            ("remembered_webcam_box", self._pixels(box, analysis_w, analysis_h))
            for box in known_boxes
        )

        # The cam border never moves, so it must survive the median of all frames, where gameplay averages out; only
        # then does each frame's own border (or the streamer inside the box) count as support.
        median = np.median(np.array(images), axis=0).astype(np.uint8)
        best: tuple[str, Box, list[bool]] | None = None
        for reason, box in candidates:
            if (border_strength(median, box) or 0.0) < 0.5:
                continue
            confirmed = [
                (border_strength(image, box) or 0.0) >= 0.5
                or (index in hits and self._inside(hits[index], box))
                for index, image in enumerate(images)
            ]
            if best is None or sum(confirmed) > sum(best[2]):
                best = (reason, box, confirmed)

        for index, (identifier, timestamp, _) in enumerate(samples):
            confirmed_here = best is not None and best[2][index]
            matched = hits.get(index)
            observation: FaceObservation = (
                "webcam_border"
                if confirmed_here
                else "no_face"
                if not detections[index]
                else "ambiguous"
            )
            evidence.append(
                FramingEvidence(
                    frame_id=identifier,
                    timestamp_ms=timestamp,
                    face=self._normalized(matched, analysis_w, analysis_h)
                    if matched is not None
                    else None,
                    observation=observation,
                )
            )
        if best is None:
            return plan("no_webcam_border" if candidates else "no_stable_face")
        reason, box, confirmed = best
        support = sum(confirmed)
        if (
            support < self.policy.minimum_samples
            or support / len(images) < self.policy.minimum_support
        ):
            return plan("webcam_border_not_persistent", support=support)
        left, top, right, bottom = box
        rectangle = NormalizedRectangle(
            x=left / analysis_w,
            y=top / analysis_h,
            width=(right - left) / analysis_w,
            height=(bottom - top) / analysis_h,
        )
        if support / len(images) < self.policy.minimum_confidence:
            return plan("uncertain_webcam_box", support=support)
        return plan(reason, rectangle, support)

    @staticmethod
    def _default_faces() -> FaceFinder:
        from .yunet import YuNetFaces

        return YuNetFaces().detect

    @staticmethod
    def _read(path: Path, width: int, height: int) -> Image | None:
        cv2 = opencv()

        image = cv2.imread(str(path))
        if image is None:
            return None
        frame_h, frame_w = image.shape[:2]
        if (
            abs(frame_w / frame_h / (width / height) - 1)
            > DEFAULT_FRAMING_POLICY.maximum_image_aspect_error
        ):
            return None
        scale = ANALYSIS_WIDTH / frame_w
        if scale < 1:
            image = cv2.resize(
                image, (ANALYSIS_WIDTH, round(frame_h * scale)), interpolation=cv2.INTER_AREA
            )
        return np.asarray(image, dtype=np.uint8)

    @staticmethod
    def _sane(box: Box, face: Face, width: int, height: int) -> bool:
        """A webcam overlay, not a full-screen camera or a sliver: bounded size, and it holds the face with room."""
        left, top, right, bottom = box
        fx, fy, fw, fh = face
        return (
            0.08 < (right - left) / width < 0.6
            and 0.08 < (bottom - top) / height < 0.7
            and left <= fx
            and right >= fx + fw
            and top <= fy
            and bottom >= fy + fh
            and right - left > 1.2 * fw
            and bottom - top > 1.2 * fh
        )

    @staticmethod
    def _inside(face: Face, box: Box) -> bool:
        fx, fy, fw, fh = face
        left, top, right, bottom = box
        return left <= fx and right >= fx + fw and top <= fy and bottom >= fy + fh

    @staticmethod
    def _pixels(box: NormalizedRectangle, width: int, height: int) -> Box:
        return (
            round(box.x * width),
            round(box.y * height),
            round((box.x + box.width) * width),
            round((box.y + box.height) * height),
        )

    @staticmethod
    def _normalized(face: Face, width: int, height: int) -> NormalizedRectangle:
        fx, fy, fw, fh = face
        left, top = max(0.0, fx / width), max(0.0, fy / height)
        return NormalizedRectangle(
            x=left,
            y=top,
            width=min(1.0, (fx + fw) / width) - left,
            height=min(1.0, (fy + fh) / height) - top,
        )

    @staticmethod
    def _samples(
        frames: list[dict[str, object]], source_digest: str
    ) -> list[tuple[str, int, Path]]:
        observed: dict[int, tuple[str, int, Path]] = {}
        identifiers: set[str] = set()
        for frame in frames:
            identifier, timestamp, filename = (
                frame.get("id"),
                frame.get("timestamp_ms"),
                frame.get("file"),
            )
            if (
                not isinstance(identifier, str)
                or not identifier
                or identifier in identifiers
                or not isinstance(timestamp, int)
                or isinstance(timestamp, bool)
                or timestamp < 0
                or not isinstance(filename, str)
                or not filename
                or frame.get("source_digest", source_digest) != source_digest
            ):
                raise ValueError("Invalid sampled frame identity")
            identifiers.add(identifier)
            observed.setdefault(timestamp, (identifier, timestamp, Path(filename)))
        return sorted(observed.values(), key=lambda sample: sample[1])
