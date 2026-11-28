from pathlib import Path

from .contracts import FaceDetections, FaceDetectionUnavailable, NormalizedRectangle, PixelRectangle
from .opencv import opencv
from .policy import DEFAULT_FRAMING_POLICY, HAAR_CLASSIFIER_FILENAME, FramingPolicy


class HaarFaceDetector:
    def __init__(self, policy: FramingPolicy = DEFAULT_FRAMING_POLICY) -> None:
        self.policy = policy

    def detect(self, image: Path) -> FaceDetections:
        cv2 = opencv()
        from cv2.data import haarcascades

        if image.stat().st_size > self.policy.maximum_image_bytes:
            raise ValueError("Sampled image exceeds framing byte limit")
        pixels = cv2.imread(str(image), cv2.IMREAD_GRAYSCALE)
        if pixels is None:
            raise ValueError("Sampled image could not be decoded")
        height, width = pixels.shape
        if width * height > self.policy.maximum_image_pixels:
            raise ValueError("Sampled image exceeds framing pixel limit")
        classifier = Path(haarcascades) / HAAR_CLASSIFIER_FILENAME
        if not classifier.is_file():
            raise FaceDetectionUnavailable("Bundled Haar classifier is unavailable")
        cascade = cv2.CascadeClassifier(str(classifier))
        if cascade.empty():
            raise FaceDetectionUnavailable("Haar face detector data is unavailable")
        faces = cascade.detectMultiScale(
            pixels,
            scaleFactor=self.policy.haar_scale_factor,
            minNeighbors=self.policy.haar_minimum_neighbors,
            minSize=(self.policy.haar_minimum_pixels, self.policy.haar_minimum_pixels),
        )
        return FaceDetections(
            width=int(width),
            height=int(height),
            faces=[
                NormalizedRectangle.from_pixels(
                    PixelRectangle(x=int(x), y=int(y), width=int(w), height=int(h)),
                    int(width),
                    int(height),
                )
                for x, y, w, h in faces
            ],
        )
