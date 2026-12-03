"""Selection of an operator from Ricardo's documented Vision metadata."""

import json
import unittest
from unittest.mock import Mock

from rosie_interaction.personal_recognition_executor import (
    INTRODUCTION, PersonalRecognitionExecutor
)
from rosie_interaction.vision_persons import VisionPersons


class TestNearestPersonMetadata(unittest.TestCase):

    def setUp(self):
        self.now = 10.0
        self.stream = VisionPersons(clock=lambda: self.now)

    def push(self, people):
        self.assertTrue(self.stream.receive(json.dumps({
            "frame_id": "camera_color_optical_frame",
            "stamp": {"sec": 1793905960, "nanosec": 282475342},
            "width": 1280, "height": 720, "count": len(people),
            "persons": people
        })))

    def test_real_unregistered_person_payload(self):
        self.push([{
            "track_id": 1, "class_id": 0, "class_name": "person",
            "confidence": 0.9551,
            "bbox": {"x1": 660, "y1": 223, "x2": 1040, "y2": 714},
            "distance_m": 0.779,
            "xyz": {"x": 0.18, "y": 0.03, "z": 0.779},
            "depth_status": "valid", "tracking_state": "stable",
            "identified": False, "person_id": None, "name": None,
            "identity_state": "uncertain", "face": None,
        }])
        self.assertEqual(self.stream.nearest_visible()["track_id"], 1)
        self.assertEqual(self.stream.visible_count(), 1)
        self.assertIsNone(self.stream.find_registered("Alice"))

    def test_picks_nearest_with_valid_depth_and_track(self):
        self.push([{"track_id": 4, "distance_m": 1.35, "depth_status": "valid"},
                   {"track_id": 8, "distance_m": 0.74, "depth_status": "valid"},
                   {"track_id": 9, "distance_m": 1.2, "depth_status": "valid"}])
        self.assertEqual(self.stream.nearest_visible()["track_id"], 8)

    def test_does_not_guess_when_depth_invalid_or_missing(self):
        for second in (None, float('nan'), float('inf'), -1, 0, True):
            people = [{"track_id": 1, "distance_m": 0.85, "depth_status": "valid"},
                      {"track_id": 2, "depth_status": "valid"}]
            if second is not None:
                people[1]["distance_m"] = second
            self.push(people)
            self.assertIsNone(self.stream.nearest_visible())

    def test_rejects_invalid_depth_status(self):
        self.push([{"track_id": 1, "distance_m": 0.65, "depth_status": "invalid"},
                   {"track_id": 2, "distance_m": 1.2, "depth_status": "valid"}])
        self.assertIsNone(self.stream.nearest_visible())

    def test_rejects_ambiguous_nearest_distances(self):
        self.push([{"track_id": 1, "distance_m": 0.70},
                   {"track_id": 2, "distance_m": 0.78}])
        self.assertIsNone(self.stream.nearest_visible())

    def test_rejects_invalid_or_duplicate_track_ids(self):
        for invalid in (0, None, "5", True):
            self.push([{"track_id": invalid, "distance_m": 0.6},
                       {"track_id": 2, "distance_m": 1.1}])
            self.assertIsNone(self.stream.nearest_visible())
        self.push([{"track_id": 5, "distance_m": 0.6},
                   {"track_id": 5, "distance_m": 1.1}])
        self.assertIsNone(self.stream.nearest_visible())

    def test_never_uses_expired_observation(self):
        self.push([{"track_id": 1, "distance_m": 0.75}])
        self.now += 3.0
        self.assertIsNone(self.stream.nearest_visible())

    def test_empty_frame_returns_no_nearest(self):
        self.push([])
        self.assertIsNone(self.stream.nearest_visible())


class TestClosestOperatorGreeting(unittest.TestCase):

    def setUp(self):
        self.now = 10.0
        self.stream = VisionPersons(clock=lambda: self.now)
        self.vision = Mock()
        self.vision.send_register_request.return_value = True
        self.vision.is_active.return_value = False
        self.say = Mock()
        self.done = Mock()
        self.executor = PersonalRecognitionExecutor(
            self.vision, self.say, self.done, persons=self.stream,
            clock=lambda: self.now
        )
        self.executor.start()

    def push(self, persons):
        self.assertTrue(self.stream.receive(json.dumps({"persons": persons})))

    def test_multiple_people_target_nearest_track_on_registration(self):
        self.push([{"track_id": 3, "distance_m": 1.55},
                   {"track_id": 11, "distance_m": 0.85}])
        self.now += 2.0
        self.executor.update()
        self.say.assert_called_once_with(INTRODUCTION)
        self.assertEqual(self.executor.selected_track_id, 11)
        self.assertTrue(self.executor.speech_finished(INTRODUCTION))
        self.assertTrue(self.executor.operator_arrived("Alice"))
        kwargs = self.vision.send_register_request.call_args.kwargs
        self.assertEqual(kwargs["track_id"], 11)
        self.assertEqual(self.vision.send_register_request.call_args.args, ("Alice",))

    def test_ambiguous_depth_does_not_greet_or_register(self):
        self.push([{"track_id": 3, "distance_m": 0.9},
                   {"track_id": 11, "distance_m": 0.92}])
        self.now += 2.0
        self.executor.update()
        self.say.assert_not_called()
        self.vision.send_register_request.assert_not_called()

    def test_single_person_without_depth_still_greets(self):
        self.push([{"track_id": 6, "identified": False}])
        self.now += 2.0
        self.executor.update()
        self.assertEqual(self.executor.selected_track_id, 6)
        self.assertTrue(self.executor.speech_finished(INTRODUCTION))
        self.assertTrue(self.executor.operator_arrived("Alice"))
        self.assertEqual(self.vision.send_register_request.call_args.kwargs["track_id"], 6)

    def test_fallback_to_count_people_when_stream_expired(self):
        self.push([{"track_id": 6, "distance_m": 0.75}])
        self.now += 3.0
        self.executor.update()
        self.vision.send_count_people_request.assert_called_once()

    def test_count_service_fallback_does_not_select_from_crowd(self):
        self.now += 2
        self.executor.update()
        self.vision.send_count_people_request.assert_called_once()
        self.executor._presence_checked(True, 3)
        self.say.assert_not_called()
        self.assertIsNone(self.executor.selected_track_id)

    def test_selected_track_resets_for_next_trial(self):
        self.push([{"track_id": 7, "distance_m": 0.75}])
        self.now += 2
        self.executor.update()
        self.assertEqual(self.executor.selected_track_id, 7)
        self.executor.request_cancel()
        self.assertTrue(self.executor.start())
        self.assertIsNone(self.executor.selected_track_id)


if __name__ == '__main__':
    unittest.main()
