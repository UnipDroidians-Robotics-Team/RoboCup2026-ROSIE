"""ROS 2 Vision object JSON: name/category/object ID are not Action goals."""

import json
import unittest

from rosie_interaction.vision_objects import VisionObjects


def sample_payload():
    return {
        "frame_id": "camera_color_optical_frame",
        "stamp": {"sec": 1793919699, "nanosec": 805079834},
        "width": 1280,
        "height": 720,
        "count": 2,
        "objects": [
            {"track_id": 1, "class_id": 39, "class_name": "bottle",
             "confidence": 0.7788, "name": "bottle", "category": "container",
             "object_id": "451665ebf6264d2791eec07386ef7794:39:1",
             "bbox": {"x1": 847, "y1": 450, "x2": 928, "y2": 707},
             "distance_m": 0.536},
            {"track_id": 8, "class_id": 80, "class_name": "monster",
             "confidence": 0.9077, "name": "monster", "category": "unknown",
             "object_id": "451665ebf6264d2791eec07386ef7794:80:8",
             "bbox": {"x1": 923, "y1": 468, "x2": 998, "y2": 627},
             "distance_m": 0.688}
        ]
    }


class TestVisionObjects(unittest.TestCase):
    def setUp(self):
        self.now = 10.0
        self.monitor = VisionObjects(clock=lambda: self.now)
        self.payload = sample_payload()

    def test_receives_real_shape(self):
        self.assertTrue(self.monitor.receive(json.dumps(self.payload)))
        self.assertEqual(self.monitor.frame_id, "camera_color_optical_frame")
        self.assertEqual(len(self.monitor.current_objects()), 2)

    def test_keeps_textual_id_not_track_id(self):
        self.monitor.receive(json.dumps(self.payload))
        obj = self.monitor.find_by_id(self.payload["objects"][0]["object_id"])
        self.assertEqual(obj["name"], "bottle")
        self.assertEqual(obj["category"], "container")
        self.assertEqual(obj["track_id"], 1)
        self.assertIsNone(self.monitor.find_by_id("1"))

    def test_unknown_category_is_observation_not_authorization(self):
        self.monitor.receive(json.dumps(self.payload))
        self.assertEqual(self.monitor.current_objects()[1]["category"], "unknown")

    def test_stale_frame_cannot_supply_ids(self):
        self.monitor.receive(json.dumps(self.payload))
        self.now = 13.0
        self.assertIsNone(self.monitor.current_objects())
        self.assertIsNone(self.monitor.find_by_id(self.payload["objects"][0]["object_id"]))

    def test_empty_scene_is_not_missing_frame(self):
        self.payload["objects"] = []
        self.payload["count"] = 0
        self.assertTrue(self.monitor.receive(json.dumps(self.payload)))
        self.assertEqual(self.monitor.current_objects(), [])

    def test_rejects_count_mismatch(self):
        self.payload["count"] = 3
        self.assertFalse(self.monitor.receive(json.dumps(self.payload)))

    def test_rejects_duplicate_ids(self):
        self.payload["objects"][1]["object_id"] = self.payload["objects"][0]["object_id"]
        self.assertFalse(self.monitor.receive(json.dumps(self.payload)))

    def test_rejects_invalid_bounding_box(self):
        self.payload["objects"][0]["bbox"]["x2"] = 1400
        self.assertFalse(self.monitor.receive(json.dumps(self.payload)))

    def test_rejects_invalid_confidence(self):
        self.payload["objects"][0]["confidence"] = 3.0
        self.assertFalse(self.monitor.receive(json.dumps(self.payload)))

    def test_rejects_empty_identifier(self):
        self.payload["objects"][0]["object_id"] = ""
        self.assertFalse(self.monitor.receive(json.dumps(self.payload)))

    def test_rejects_invalid_json(self):
        for text in ('', '{', '[]', 'null', '"objects"', None):
            with self.subTest(text=text):
                self.assertFalse(self.monitor.receive(text))

    def test_invalid_frame_preserves_previous_valid_observation(self):
        self.monitor.receive(json.dumps(self.payload))
        self.payload["objects"] = [{}]
        self.payload["count"] = 1
        self.assertFalse(self.monitor.receive(json.dumps(self.payload)))
        self.assertEqual(len(self.monitor.current_objects()), 2)

    def test_returns_independent_top_level_records(self):
        self.monitor.receive(json.dumps(self.payload))
        items = self.monitor.current_objects()
        items[0]["name"] = "changed"
        self.assertEqual(self.monitor.current_objects()[0]["name"], "bottle")


if __name__ == "__main__":
    unittest.main()
