import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

from clip_factory.app.pipeline import webcam_memory
from clip_factory.app.pipeline.webcam_memory import remembered_webcam_boxes
from clip_factory.features.processing import FRAMING_ESTIMATOR_ID, NormalizedRectangle


def box(x: float) -> dict[str, float]:
    return {"x": x, "y": 0.1, "width": 0.2, "height": 0.2}


class StubPlan:
    @staticmethod
    def model_validate(framing: dict[str, Any]) -> SimpleNamespace:
        rect = framing.get("webcam_rect")
        return SimpleNamespace(
            supported=framing["supported"],
            producer=framing["producer"],
            webcam_rect=NormalizedRectangle.model_validate(rect) if rect else None,
        )


class WebcamMemoryTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        patcher = patch.object(webcam_memory, "FramingPlan", StubPlan)
        patcher.start()
        self.addCleanup(patcher.stop)

    def remembered(self, packets: list[dict[str, Any] | str]) -> list[NormalizedRectangle]:
        files: dict[str, Path] = {}
        for index, packet in enumerate(packets):
            path = self.root / f"packet-{index}.json"
            path.write_text(
                packet if isinstance(packet, str) else json.dumps({"framing": packet}),
                encoding="utf-8",
            )
            files[f"packet-{index}"] = path
        files["missing"] = self.root / "missing.json"
        db = MagicMock()
        rows = [{"packet": name} for name in ["missing", *files.keys() - {"missing"}]]
        rows.sort(key=lambda row: row["packet"])
        db.connection.return_value.__enter__.return_value.execute.return_value.fetchall.return_value = rows
        store = SimpleNamespace(path_for=lambda artifact: files[artifact])
        return remembered_webcam_boxes(db, store, "Creator")  # type: ignore[arg-type]

    def test_only_current_supported_boxes_are_remembered_once_each(self) -> None:
        current = {"supported": True, "producer": FRAMING_ESTIMATOR_ID}
        boxes = self.remembered(
            [
                {**current, "webcam_rect": box(0.10)},
                {**current, "webcam_rect": box(0.105)},
                {**current, "webcam_rect": box(0.50)},
                {"supported": True, "producer": "older-face-estimator", "webcam_rect": box(0.30)},
                {"supported": False, "producer": FRAMING_ESTIMATOR_ID, "webcam_rect": box(0.70)},
                "{not json",
            ]
        )
        self.assertEqual([round(item.x, 3) for item in boxes], [0.1, 0.5])

    def test_at_most_three_boxes_and_none_without_a_creator(self) -> None:
        current = {"supported": True, "producer": FRAMING_ESTIMATOR_ID}
        boxes = self.remembered([{**current, "webcam_rect": box(x)} for x in (0.1, 0.3, 0.5, 0.7)])
        self.assertEqual(len(boxes), webcam_memory.REMEMBERED_BOXES)
        self.assertEqual(remembered_webcam_boxes(MagicMock(), MagicMock(), ""), [])


if __name__ == "__main__":
    unittest.main()
