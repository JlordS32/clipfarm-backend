import math
from pathlib import Path
from statistics import median

from .contracts import (
    PERSISTENT_EDGE_ESTIMATOR_ID,
    SOURCE_DIGEST,
    FaceDetections,
    FaceDetectionUnavailable,
    FaceDetector,
    FaceObservation,
    FramingEvidence,
    FramingPlan,
    NormalizedRectangle,
)
from .detector import HaarFaceDetector
from .geometry import context_rectangle, intersection_over_union, supported_face
from .policy import DEFAULT_FRAMING_POLICY, FramingPolicy


def _median_rectangle(faces: list[NormalizedRectangle]) -> NormalizedRectangle:
    return NormalizedRectangle(
        x=median(face.x for face in faces),
        y=median(face.y for face in faces),
        width=median(face.width for face in faces),
        height=median(face.height for face in faces),
    )


class HaarConsensusFramingEstimator:
    def __init__(
        self, detector: FaceDetector | None = None, policy: FramingPolicy = DEFAULT_FRAMING_POLICY
    ) -> None:
        self.policy = policy
        self.detector = HaarFaceDetector(policy) if detector is None else detector

    def estimate(
        self, frames: list[dict[str, object]], source_digest: str, width: int, height: int
    ) -> FramingPlan:
        if (
            not SOURCE_DIGEST.fullmatch(source_digest)
            or not isinstance(width, int)
            or isinstance(width, bool)
            or not isinstance(height, int)
            or isinstance(height, bool)
            or width <= 0
            or height <= 0
        ):
            raise ValueError("Framing requires source identity and positive dimensions")
        evidence: list[FramingEvidence] = []
        detector_unavailable = False

        def plan(
            reason: str,
            rectangle: NormalizedRectangle | None = None,
            confidence: float = 0.0,
            support: int = 0,
        ) -> FramingPlan:
            return FramingPlan(
                producer=PERSISTENT_EDGE_ESTIMATOR_ID,
                source_digest=source_digest,
                source_width=width,
                source_height=height,
                supported=rectangle is not None,
                webcam_rect=rectangle,
                confidence=confidence,
                support_count=support,
                sample_count=len(evidence),
                evidence=evidence,
                reason=reason,
            )

        try:
            samples = self._samples(frames, source_digest)
        except ValueError:
            return plan("invalid_sample_metadata")
        # Detect every face per frame first; which face is the webcam is decided across frames, not per frame.
        detections: list[tuple[str, int, list[NormalizedRectangle]]] = []
        for identifier, timestamp, image in samples:
            try:
                detected = FaceDetections.model_validate(self.detector.detect(image))
            except FaceDetectionUnavailable:
                detector_unavailable = True
                evidence.append(
                    FramingEvidence(
                        frame_id=identifier, timestamp_ms=timestamp, observation="unreadable"
                    )
                )
                continue
            except (OSError, ValueError, ImportError):
                evidence.append(
                    FramingEvidence(
                        frame_id=identifier, timestamp_ms=timestamp, observation="unreadable"
                    )
                )
                continue
            ratio_error = abs(detected.width / detected.height / (width / height) - 1)
            if ratio_error > self.policy.maximum_image_aspect_error and detected.faces:
                evidence.append(
                    FramingEvidence(
                        frame_id=identifier, timestamp_ms=timestamp, observation="unsupported"
                    )
                )
                continue
            detections.append((identifier, timestamp, detected.faces))
        if detector_unavailable:
            return plan("face_detector_unavailable")
        if any(item.observation == "unreadable" for item in evidence):
            return plan("unreadable_sample")
        if any(item.observation == "unsupported" for item in evidence):
            return plan("unsupported_face_region")

        # A webcam stays in one small edge region while game characters and false detections come and go, so the
        # webcam is the edge face matched in the most frames. Other faces are ignored rather than disqualifying.
        edge_faces = [
            face
            for _, _, faces in detections
            for face in faces
            if supported_face(face, self.policy)
        ]
        matches = (
            self._persistent_matches(
                detections, max(edge_faces, key=lambda c: self._support(detections, c))
            )
            if edge_faces
            else {}
        )
        # Head movement jitters the face box inside a fixed webcam. Frames that drift off the consensus count as
        # unmatched instead of sinking the whole source; the support ratio below is then judged on the rest.
        consensus_passes = 2
        for _ in range(consensus_passes):
            if not matches:
                break
            centre = _median_rectangle(list(matches.values()))
            matches = {key: face for key, face in matches.items() if self._stable(face, centre)}
        for identifier, timestamp, faces in detections:
            matched = matches.get(identifier)
            observation: FaceObservation = (
                "single_edge_face"
                if matched is not None
                else "no_face"
                if not faces
                else "ambiguous"
            )
            evidence.append(
                FramingEvidence(
                    frame_id=identifier,
                    timestamp_ms=timestamp,
                    face=matched,
                    observation=observation,
                )
            )
        evidence.sort(key=lambda item: item.timestamp_ms)
        if len(evidence) < self.policy.minimum_samples:
            return plan("insufficient_distinct_samples")
        if evidence[-1].timestamp_ms - evidence[0].timestamp_ms < self.policy.minimum_span_ms:
            return plan("insufficient_temporal_span")
        if not edge_faces:
            return plan(
                "unsupported_face_region"
                if any(faces for _, _, faces in detections)
                else "no_face_observed"
            )
        eligible = [
            item.face
            for item in evidence
            if item.observation == "single_edge_face" and item.face is not None
        ]
        if (
            len(eligible) < self.policy.minimum_samples
            or len(eligible) / len(evidence) < self.policy.minimum_support
        ):
            return plan("insufficient_face_support", support=len(eligible))
        # A second, separate region persisting as strongly means two candidate cameras; refuse to guess.
        others = [
            (identifier, timestamp, [face for face in faces if face is not matches.get(identifier)])
            for identifier, timestamp, faces in detections
        ]
        rivals = [
            face for _, _, faces in others for face in faces if supported_face(face, self.policy)
        ]
        if (
            rivals
            and len(
                self._persistent_matches(
                    others, max(rivals, key=lambda c: self._support(others, c))
                )
            )
            / len(evidence)
            >= self.policy.minimum_support
        ):
            return plan("multiple_faces_ambiguous", support=len(eligible))
        if (
            evidence[0].observation != "single_edge_face"
            or evidence[-1].observation != "single_edge_face"
        ):
            return plan("incomplete_temporal_coverage", support=len(eligible))
        consensus = _median_rectangle(eligible)
        overlaps = [intersection_over_union(face, consensus) for face in eligible]
        stable = [self._stable(face, consensus) for face in eligible]
        if not all(stable):
            return plan("unstable_face_region", support=sum(stable))
        # The typical overlap, not the single worst frame, so one jittery detection cannot veto a steady webcam.
        confidence = len(eligible) / len(evidence) * median(overlaps)
        if confidence < self.policy.minimum_confidence:
            return plan("uncertain_face_consensus", confidence=confidence, support=len(eligible))
        rectangle = context_rectangle(consensus, width, height, self.policy)
        if rectangle is None:
            return plan("unsupported_context_crop", confidence=confidence, support=len(eligible))
        return plan("persistent_edge_face_heuristic", rectangle, confidence, len(eligible))

    def _persistent_matches(
        self,
        detections: list[tuple[str, int, list[NormalizedRectangle]]],
        candidate: NormalizedRectangle,
    ) -> dict[str, NormalizedRectangle]:
        """Per frame, the supported face that stays with the candidate region, preferring the closest overlap."""
        matches: dict[str, NormalizedRectangle] = {}
        for identifier, _, faces in detections:
            stable = [
                face
                for face in faces
                if supported_face(face, self.policy) and self._stable(face, candidate)
            ]
            if stable:
                matches[identifier] = max(
                    stable, key=lambda face: intersection_over_union(face, candidate)
                )
        return matches

    def _support(
        self,
        detections: list[tuple[str, int, list[NormalizedRectangle]]],
        candidate: NormalizedRectangle,
    ) -> int:
        return len(self._persistent_matches(detections, candidate))

    def _stable(self, face: NormalizedRectangle, consensus: NormalizedRectangle) -> bool:
        drift = math.hypot(
            face.x + face.width / 2 - consensus.x - consensus.width / 2,
            face.y + face.height / 2 - consensus.y - consensus.height / 2,
        )
        scale = max(
            face.width / consensus.width,
            consensus.width / face.width,
            face.height / consensus.height,
            consensus.height / face.height,
        )
        return (
            drift <= self.policy.maximum_center_drift
            and scale <= self.policy.maximum_scale_ratio
            and intersection_over_union(face, consensus) >= self.policy.minimum_overlap
        )

    def _samples(
        self, frames: list[dict[str, object]], source_digest: str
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
        samples = sorted(observed.values(), key=lambda sample: sample[1])
        if len(samples) > self.policy.maximum_samples:
            last = len(samples) - 1
            samples = [
                samples[round(index * last / (self.policy.maximum_samples - 1))]
                for index in range(self.policy.maximum_samples)
            ]
        return samples
