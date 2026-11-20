from .contracts import NormalizedRectangle
from .policy import FramingPolicy


def intersection_over_union(left: NormalizedRectangle, right: NormalizedRectangle) -> float:
    width = max(0.0, min(left.x + left.width, right.x + right.width) - max(left.x, right.x))
    height = max(0.0, min(left.y + left.height, right.y + right.height) - max(left.y, right.y))
    intersection = width * height
    return intersection / (left.width * left.height + right.width * right.height - intersection)


def supported_face(face: NormalizedRectangle, policy: FramingPolicy) -> bool:
    center_x = face.x + face.width / 2
    center_y = face.y + face.height / 2
    edge = min(center_x, 1 - center_x, center_y, 1 - center_y) <= policy.edge_band
    return (
        edge
        and policy.minimum_face_width <= face.width <= policy.maximum_face_width
        and policy.minimum_face_height <= face.height <= policy.maximum_face_height
        and face.width * face.height <= policy.maximum_face_area
    )


def context_rectangle(
    face: NormalizedRectangle, width: int, height: int, policy: FramingPolicy
) -> NormalizedRectangle | None:
    center_x = face.x + face.width / 2
    center_y = face.y + face.height / 2
    left = max(0.0, center_x - face.width * policy.context_width_scale / 2)
    top = max(0.0, center_y - face.height * policy.context_height_scale / 2)
    right = min(1.0, center_x + face.width * policy.context_width_scale / 2)
    bottom = min(1.0, center_y + face.height * policy.context_height_scale / 2)
    area = (right - left) * (bottom - top)
    aspect = (right - left) * width / ((bottom - top) * height)
    if not (
        policy.minimum_context_area <= area <= policy.maximum_context_area
        and policy.minimum_context_aspect <= aspect <= policy.maximum_context_aspect
    ):
        return None
    return NormalizedRectangle(x=left, y=top, width=right - left, height=bottom - top)
