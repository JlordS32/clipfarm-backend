from types import ModuleType

from clip_factory.infrastructure.cpu import media_threads


def opencv() -> ModuleType:
    """OpenCV, loaded on first use, limited to the media thread budget instead of every core."""
    import cv2

    cv2.setNumThreads(media_threads())
    return cv2
